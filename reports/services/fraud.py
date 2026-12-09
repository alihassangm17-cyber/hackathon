"""Rule-based heuristic fraud detection for reports and claims."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING

from django.utils import timezone
from rapidfuzz import fuzz

from reports.models import FraudLevel, Match, Report
from reports.services.images import hamming_distance

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser

URL_PATTERN = re.compile(
    r"(?:https?://\S+|www\.\S+|\b[a-zA-Z0-9-]+\.(?:com|org|net|edu|io|me|ly|pk|info|biz)\b)",
    re.IGNORECASE,
)
PHONE_CANDIDATE_PATTERN = re.compile(r"(?:\+?\d[\d\s\-().]{6,}\d)")
WHATSAPP_PATTERN = re.compile(r"\b(?:whatsapp|whats\s*app|wa\.me)\b", re.IGNORECASE)
TELEGRAM_PATTERN = re.compile(r"\b(?:telegram|t\.me)\b", re.IGNORECASE)


def score_to_fraud_level(score: int) -> str:
    """Convert numeric risk score (0-100) into LOW, MEDIUM, or HIGH."""
    if score >= 60:
        return FraudLevel.HIGH
    if score >= 30:
        return FraudLevel.MEDIUM
    return FraudLevel.LOW


def _contains_contact_bait(text: str) -> list[str]:
    """Detect phone numbers, URLs, WhatsApp, or Telegram references in public text."""
    findings: list[str] = []
    if not text:
        return findings

    if URL_PATTERN.search(text):
        findings.append("URL")

    for candidate in PHONE_CANDIDATE_PATTERN.findall(text):
        digits_count = sum(1 for ch in candidate if ch.isdigit())
        if digits_count >= 8:
            findings.append("phone number")
            break

    if WHATSAPP_PATTERN.search(text):
        findings.append("WhatsApp reference")

    if TELEGRAM_PATTERN.search(text):
        findings.append("Telegram reference")

    return findings


def _normalize_for_duplicate_check(text: str) -> str:
    return " ".join((text or "").lower().split())


def evaluate_report_fraud(report: Report) -> tuple[int, str, list[str]]:
    """Evaluate heuristic risk rules for a Report and return (score, level, reasons)."""
    score = 0
    reasons: list[str] = []
    now = timezone.now()

    other_reports_qs = Report.objects.all()
    if report.pk:
        other_reports_qs = other_reports_qs.exclude(pk=report.pk)

    # Rule 1: Reused photograph across different users (same report_type only).
    if report.image_hash:
        cross_user_candidates = (
            other_reports_qs.filter(report_type=report.report_type)
            .exclude(reporter=report.reporter)
            .exclude(image_hash="")
            .values_list("id", "image_hash")
        )
        for other_id, other_hash in cross_user_candidates:
            try:
                if hamming_distance(report.image_hash, other_hash) <= 4:
                    score += 50
                    reasons.append(
                        f"Uploaded image closely matches another user's {report.report_type} report (#{other_id})."
                    )
                    break
            except ValueError:
                continue

        # Rule 2: Same user repeatedly reuses the same photograph (>= 2 other reports).
        own_same_photo_count = (
            other_reports_qs.filter(reporter=report.reporter, image_hash=report.image_hash).count()
        )
        if own_same_photo_count >= 2:
            score += 40
            reasons.append(
                f"User has reused this exact photograph in {own_same_photo_count} earlier reports."
            )

    # Rule 3: Contact bait in public description.
    bait_findings = _contains_contact_bait(report.description)
    if bait_findings:
        score += 25
        reasons.append(
            f"Public description appears to contain contact details ({', '.join(bait_findings)})."
        )

    # Rule 4: Report submission bursts (>= 5 reports in the last hour including current).
    one_hour_ago = now - timedelta(hours=1)
    recent_count = other_reports_qs.filter(
        reporter=report.reporter,
        created_at__gte=one_hour_ago,
    ).count()
    total_recent = recent_count + 1
    if total_recent >= 5:
        score += 30
        reasons.append(
            f"High submission rate: {total_recent} reports submitted within the last hour."
        )

    # Rule 5: Near-duplicate own descriptions (>= 95% similarity).
    norm_current = _normalize_for_duplicate_check(report.description)
    if norm_current:
        earlier_descriptions = (
            other_reports_qs.filter(reporter=report.reporter)
            .values_list("id", "description")
        )
        for other_id, other_desc in earlier_descriptions:
            norm_other = _normalize_for_duplicate_check(other_desc)
            if norm_other and fuzz.ratio(norm_current, norm_other) >= 95:
                score += 20
                reasons.append(
                    f"Description is nearly identical (>=95%) to earlier report #{other_id}."
                )
                break

    # Rule 6: Very new account (< 10 minutes old).
    if (
        report.reporter
        and report.reporter.date_joined
        and now - report.reporter.date_joined < timedelta(minutes=10)
    ):
        score += 10
        reasons.append("Report submitted by a newly created account (under 10 minutes old).")

    capped_score = min(100, score)
    level = score_to_fraud_level(capped_score)
    return capped_score, level, reasons


def apply_report_fraud_assessment(report: Report, save: bool = True) -> Report:
    """Run report fraud evaluation and persist results on the Report instance."""
    score, level, reasons = evaluate_report_fraud(report)
    report.fraud_score = score
    report.fraud_level = level
    report.fraud_reasons = reasons
    if save:
        report.save(update_fields=["fraud_score", "fraud_level", "fraud_reasons", "updated_at"])
    return report


def evaluate_claim_fraud(
    match: Match,
    user: AbstractBaseUser,
    answer: str,
) -> tuple[int, str, list[str]]:
    """Evaluate heuristic risk rules for a verification claim attempt."""
    score = 0
    reasons: list[str] = []
    now = timezone.now()

    other_user_claims = Match.objects.filter(lost_report__reporter=user).exclude(pk=match.pk)

    # Previous claims in last 24 hours.
    twenty_four_hours_ago = now - timedelta(hours=24)
    recent_claims_count = other_user_claims.filter(
        claim_requested_at__gte=twenty_four_hours_ago
    ).count()
    if recent_claims_count >= 5:
        score += 40
        reasons.append(
            f"User has submitted {recent_claims_count} claims in the past 24 hours (5+ threshold)."
        )
    elif recent_claims_count >= 3:
        score += 25
        reasons.append(
            f"User has submitted {recent_claims_count} claims in the past 24 hours (3+ threshold)."
        )

    # Two or more previous finder-rejected claims.
    rejected_count = other_user_claims.filter(status=Match.Status.REJECTED_BY_FINDER).count()
    if rejected_count >= 2:
        score += 25
        reasons.append(
            f"User has {rejected_count} previously rejected verification claims."
        )

    # Answer shorter than three characters.
    cleaned_answer = (answer or "").strip()
    if len(cleaned_answer) < 3:
        score += 30
        reasons.append("Verification answer is shorter than 3 characters.")

    # Account younger than 10 minutes.
    if getattr(user, "date_joined", None) and (now - user.date_joined < timedelta(minutes=10)):
        score += 15
        reasons.append("Claim submitted by a newly created account (under 10 minutes old).")

    capped_score = min(100, score)
    level = score_to_fraud_level(capped_score)
    return capped_score, level, reasons
