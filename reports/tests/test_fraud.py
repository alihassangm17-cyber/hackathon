"""Unit and integration tests for Trackify's heuristic fraud detection."""

from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.base import ContentFile
from django.test import RequestFactory
from django.utils import timezone
from PIL import Image, ImageDraw

from reports.admin import clear_high_risk_reports_and_match
from reports.models import FraudLevel, Match, Report
from reports.services.fraud import (
    apply_report_fraud_assessment,
    evaluate_claim_fraud,
    evaluate_report_fraud,
)
from reports.services.images import populate_report_image_metadata
from reports.services.matching import generate_matches_for_report
from reports.services.workflow import ClaimBlockedByFraudError, claim_match

User = get_user_model()


def _make_distinct_image(name="photo.jpg"):
    img = Image.new("RGB", (128, 128), color=(30, 60, 120))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 80, 90], fill=(220, 180, 40))
    draw.ellipse([60, 50, 115, 115], fill=(20, 200, 120))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return ContentFile(buf.getvalue(), name=name)


def _aged_user(username, minutes_ago=60):
    user = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="StrongPassword!123",
    )
    user.date_joined = timezone.now() - timedelta(minutes=minutes_ago)
    user.save(update_fields=["date_joined"])
    return user


@pytest.mark.django_db
class TestFraudDetection:
    def test_cross_user_same_photo_same_type(self):
        u1 = _aged_user("fraud_u1")
        u2 = _aged_user("fraud_u2")

        r1 = Report(
            reporter=u1,
            report_type=Report.ReportType.FOUND,
            title="Black Wallet",
            description="Found a black leather wallet in building A.",
            category=Report.Category.ACCESSORIES,
            location="Building A",
            event_datetime=timezone.now() - timedelta(hours=5),
            image=_make_distinct_image("w1.jpg"),
            verification_question="What cards are inside?",
        )
        populate_report_image_metadata(r1)
        r1.save()

        r2 = Report(
            reporter=u2,
            report_type=Report.ReportType.FOUND,
            title="Leather Wallet",
            description="Found a different wallet in building B.",
            category=Report.Category.ACCESSORIES,
            location="Building B",
            event_datetime=timezone.now() - timedelta(hours=2),
            image=_make_distinct_image("w2.jpg"),
            verification_question="What color stitching?",
        )
        populate_report_image_metadata(r2)
        score, _level, reasons = evaluate_report_fraud(r2)
        assert score >= 50
        assert any("another user" in reason.lower() for reason in reasons)

        # Cross-user LOST vs FOUND must NOT trigger Rule 1.
        r3 = Report(
            reporter=u2,
            report_type=Report.ReportType.LOST,
            title="Lost Black Wallet",
            description="Lost my black leather wallet in building A.",
            category=Report.Category.ACCESSORIES,
            location="Building A",
            event_datetime=timezone.now() - timedelta(hours=6),
            image=_make_distinct_image("w3.jpg"),
        )
        populate_report_image_metadata(r3)
        score_lost, _, reasons_lost = evaluate_report_fraud(r3)
        assert score_lost == 0
        assert not reasons_lost

    def test_repeated_photo_within_one_account(self):
        user = _aged_user("repeat_photo_user")
        for idx in range(2):
            r = Report(
                reporter=user,
                report_type=Report.ReportType.LOST,
                title=f"Item {idx}",
                description=f"Unique description number {idx} for separate item.",
                category=Report.Category.OTHER,
                location="Campus",
                event_datetime=timezone.now() - timedelta(hours=idx + 2),
                image=_make_distinct_image(f"rep_{idx}.jpg"),
            )
            populate_report_image_metadata(r)
            r.save()

        r3 = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Third Item",
            description="Completely different third description text.",
            category=Report.Category.OTHER,
            location="Campus",
            event_datetime=timezone.now() - timedelta(hours=1),
            image=_make_distinct_image("rep_2.jpg"),
        )
        populate_report_image_metadata(r3)
        score, _, reasons = evaluate_report_fraud(r3)
        assert score >= 40
        assert any("reused this exact photograph" in reason.lower() for reason in reasons)

    def test_public_description_contact_bait(self):
        user = _aged_user("bait_user")
        report = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Blue Backpack",
            description="Call me at 0300-1234567 or check https://spam.example.com on WhatsApp.",
            category=Report.Category.BAGS,
            location="Library",
            event_datetime=timezone.now() - timedelta(hours=1),
        )
        score, _, reasons = evaluate_report_fraud(report)
        assert score >= 25
        assert any("contact details" in reason.lower() for reason in reasons)

    def test_report_bursts(self):
        user = _aged_user("burst_user")
        for idx in range(4):
            Report.objects.create(
                reporter=user,
                report_type=Report.ReportType.LOST,
                title=f"Burst Item {idx}",
                description=f"Distinct item {idx} lost in zone {idx}.",
                category=Report.Category.OTHER,
                location="Campus",
                event_datetime=timezone.now() - timedelta(hours=idx + 1),
            )
        fifth = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Burst Item 5",
            description="Fifth distinct item lost in zone 5.",
            category=Report.Category.OTHER,
            location="Campus",
            event_datetime=timezone.now() - timedelta(minutes=10),
        )
        score, _, reasons = evaluate_report_fraud(fifth)
        assert score >= 30
        assert any("submission rate" in reason.lower() for reason in reasons)

    def test_near_duplicate_descriptions(self):
        user = _aged_user("dup_desc_user")
        Report.objects.create(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Silver Watch",
            description="Lost silver Casio wristwatch near the auditorium entrance.",
            category=Report.Category.ACCESSORIES,
            location="Auditorium",
            event_datetime=timezone.now() - timedelta(hours=3),
        )
        second = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Silver Watch 2",
            description="Lost silver Casio wristwatch near the auditorium entrance!",
            category=Report.Category.ACCESSORIES,
            location="Auditorium",
            event_datetime=timezone.now() - timedelta(hours=1),
        )
        score, _, reasons = evaluate_report_fraud(second)
        assert score >= 20
        assert any("nearly identical" in reason.lower() for reason in reasons)

    def test_very_new_account(self):
        fresh = _aged_user("brand_new_user", minutes_ago=1)
        report = Report(
            reporter=fresh,
            report_type=Report.ReportType.LOST,
            title="Keys",
            description="Lost dorm keys near gate.",
            category=Report.Category.KEYS,
            location="Main Gate",
            event_datetime=timezone.now() - timedelta(minutes=30),
        )
        score, level, reasons = evaluate_report_fraud(report)
        assert score == 10
        assert level == FraudLevel.LOW
        assert any("newly created account" in reason.lower() for reason in reasons)

    def test_claim_spam_and_short_answer_blocked(self):
        owner = _aged_user("claim_spam_owner", minutes_ago=1)
        finder = _aged_user("claim_spam_finder", minutes_ago=60)

        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Samsung Smartphone",
            description="Lost black Samsung Galaxy S23 phone in library.",
            category=Report.Category.ELECTRONICS,
            location="Library",
            event_datetime=timezone.now() - timedelta(hours=48),
        )

        # Create 3 prior recent claims (2 rejected by finder)
        for idx in range(3):
            f_prev = Report.objects.create(
                reporter=finder,
                report_type=Report.ReportType.FOUND,
                title=f"Phone {idx}",
                description="Found phone.",
                category=Report.Category.ELECTRONICS,
                location="Library",
                event_datetime=timezone.now() - timedelta(hours=12),
                verification_question="Color?",
            )
            Match.objects.create(
                lost_report=lost,
                found_report=f_prev,
                score=85,
                match_level=Match.MatchLevel.STRONG,
                status=Match.Status.REJECTED_BY_FINDER if idx < 2 else Match.Status.CANCELLED,
                claim_requested_at=timezone.now() - timedelta(hours=1),
            )

        target_found = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Samsung Smartphone",
            description="Found black Samsung Galaxy S23 phone in library.",
            category=Report.Category.ELECTRONICS,
            location="Library",
            event_datetime=timezone.now() - timedelta(hours=10),
            verification_question="Sticker color?",
        )
        target_match = Match.objects.create(
            lost_report=lost,
            found_report=target_found,
            score=90,
            match_level=Match.MatchLevel.STRONG,
            status=Match.Status.SUGGESTED,
        )

        # 3+ claims (+25) + 2+ rejected (+25) + short answer "ok" (+30) + new account (+15) = 95 HIGH
        score, level, reasons = evaluate_claim_fraud(target_match, owner, "ok")
        assert score == 95
        assert level == FraudLevel.HIGH
        assert len(reasons) == 4

        with pytest.raises(ClaimBlockedByFraudError):
            claim_match(target_match, owner, "ok")

        target_match.refresh_from_db()
        assert target_match.status == Match.Status.SUGGESTED
        assert target_match.claim_fraud_level == FraudLevel.HIGH

        # After admin clearance, owner can retry claim.
        target_match.claim_fraud_reviewed = True
        target_match.save(update_fields=["claim_fraud_reviewed"])
        approved_claim = claim_match(target_match, owner, "Blue sticker")
        assert approved_claim.status == Match.Status.CLAIM_REQUESTED

    def test_high_risk_report_excluded_until_admin_reviewed(self):
        owner = _aged_user("safe_owner")
        suspicious = _aged_user("suspicious_finder", minutes_ago=1)

        Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Red Headphones",
            description="Lost red Sony headphones in student lounge.",
            category=Report.Category.ELECTRONICS,
            location="Student Lounge",
            event_datetime=timezone.now() - timedelta(hours=24),
        )

        # Trigger HIGH risk on suspicious user's FOUND report (burst + contact bait + new account = 65).
        for idx in range(4):
            Report.objects.create(
                reporter=suspicious,
                report_type=Report.ReportType.FOUND,
                title=f"Filler {idx}",
                description=f"Filler item {idx}",
                category=Report.Category.OTHER,
                location="Hall",
                event_datetime=timezone.now() - timedelta(hours=idx + 2),
                verification_question="Detail?",
            )

        high_risk = Report.objects.create(
            reporter=suspicious,
            report_type=Report.ReportType.FOUND,
            title="Red Headphones",
            description="Found red Sony headphones! Call 03001234567 or WhatsApp.",
            category=Report.Category.ELECTRONICS,
            location="Student Lounge",
            event_datetime=timezone.now() - timedelta(hours=1),
            verification_question="What brand?",
        )
        apply_report_fraud_assessment(high_risk)
        assert high_risk.fraud_level == FraudLevel.HIGH
        assert generate_matches_for_report(high_risk) == []

        # Invoke Django admin action to clear and retry matching.
        rf = RequestFactory()
        request = rf.post("/admin/reports/report/")
        request.user = User.objects.create_superuser("staff_admin", "staff@uni.edu", "AdminPass!123")
        request.session = "session"
        request._messages = FallbackStorage(request)

        model_admin = django_admin.site._registry[Report]
        clear_high_risk_reports_and_match(
            model_admin,
            request,
            Report.objects.filter(pk=high_risk.pk),
        )
        high_risk.refresh_from_db()
        assert high_risk.fraud_reviewed is True
        assert Match.objects.filter(found_report=high_risk).count() == 1
