"""Workflow state machine and report submission orchestration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from reports.models import FraudLevel, Match, Notification, Report
from reports.services.fraud import evaluate_claim_fraud, evaluate_report_fraud
from reports.services.images import populate_report_image_metadata
from reports.services.matching import generate_matches_for_report
from reports.services.notifications import create_notification

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser

logger = logging.getLogger(__name__)


class WorkflowError(Exception):
    """Base exception for workflow and domain rule violations."""

    status_code = 400

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code


class WorkflowPermissionError(WorkflowError):
    """Raised when a user is not authorized to perform a workflow action."""

    status_code = 403


class WorkflowValidationError(WorkflowError):
    """Raised when a workflow transition or input violates business rules."""

    status_code = 400


class ClaimBlockedByFraudError(WorkflowValidationError):
    """Raised when a claim attempt triggers HIGH fraud risk and requires staff review."""

    def __init__(self, message: str, score: int, level: str, reasons: list[str]):
        super().__init__(message, status_code=400)
        self.fraud_score = score
        self.fraud_level = level
        self.fraud_reasons = reasons


def submit_report(report: Report) -> tuple[Report, list[Match], str | None]:
    """Validate, process image metadata, assess fraud, save report, and run matching."""
    report.full_clean()
    populate_report_image_metadata(report)

    score, level, reasons = evaluate_report_fraud(report)
    report.fraud_score = score
    report.fraud_level = level
    report.fraud_reasons = reasons
    report.save()

    matching_error: str | None = None
    matches: list[Match] = []
    if report.is_eligible_for_matching:
        try:
            matches = generate_matches_for_report(report)
        except Exception:
            logger.exception("Matching failed after saving report %s", report.pk)
            matching_error = (
                "Your report was saved, but automatic matching could not complete right now."
            )

    return report, matches, matching_error


def _get_locked_match(match_id: int) -> Match:
    return Match.objects.select_related(
        "lost_report",
        "lost_report__reporter",
        "found_report",
        "found_report__reporter",
    ).get(pk=match_id)


def _ensure_authenticated(user: AbstractBaseUser | None) -> None:
    if not user or not getattr(user, "is_authenticated", False):
        raise WorkflowPermissionError("Authentication is required.")


def _ensure_participant(match: Match, user: AbstractBaseUser) -> bool:
    """Return True if user is the LOST owner, False if FOUND finder, else raise 403."""
    if user.id == match.lost_report.reporter_id:
        return True
    if user.id == match.found_report.reporter_id:
        return False
    raise WorkflowPermissionError("You are not a participant in this match.")


def decline_match(match: Match, user: AbstractBaseUser) -> Match:
    """Allow the LOST report owner to decline a SUGGESTED match."""
    _ensure_authenticated(user)
    with transaction.atomic():
        current = _get_locked_match(match.pk)
        if current.lost_report.reporter_id != user.id:
            raise WorkflowPermissionError("Only the lost-item owner can decline a match suggestion.")
        if current.status != Match.Status.SUGGESTED:
            raise WorkflowValidationError(
                f"Cannot decline a match with status '{current.status}'."
            )
        current.status = Match.Status.REJECTED_BY_OWNER
        current.save(update_fields=["status", "updated_at"])
        return current


def claim_match(match: Match, user: AbstractBaseUser, answer: str) -> Match:
    """Allow the LOST report owner to claim a SUGGESTED match with a verification answer."""
    _ensure_authenticated(user)
    cleaned_answer = (answer or "").strip()
    if not cleaned_answer:
        raise WorkflowValidationError("A verification answer is required to claim this match.")

    # Pre-check ownership, state, active claims, and fraud before committing state transition.
    current = _get_locked_match(match.pk)
    if current.lost_report.reporter_id != user.id:
        raise WorkflowPermissionError("Only the lost-item owner can claim a match.")
    if current.status != Match.Status.SUGGESTED:
        raise WorkflowValidationError(
            f"Cannot claim a match with status '{current.status}'."
        )
    if (
        current.lost_report.status != Report.Status.OPEN
        or current.found_report.status != Report.Status.OPEN
    ):
        raise WorkflowValidationError("Both reports must be OPEN to submit a claim.")

    has_other_active_claim = (
        Match.objects.filter(status__in=Match.ACTIVE_CLAIM_STATUSES)
        .filter(Q(lost_report=current.lost_report) | Q(found_report=current.found_report))
        .exclude(pk=current.pk)
        .exists()
    )
    if has_other_active_claim:
        raise WorkflowValidationError(
            "One of the reports already has an active recovery claim in progress."
        )

    if not current.claim_fraud_reviewed:
        fraud_score, fraud_level, fraud_reasons = evaluate_claim_fraud(
            current, user, cleaned_answer
        )
        current.claim_fraud_score = fraud_score
        current.claim_fraud_level = fraud_level
        current.claim_fraud_reasons = fraud_reasons

        if fraud_level == FraudLevel.HIGH:
            current.save(
                update_fields=[
                    "claim_fraud_score",
                    "claim_fraud_level",
                    "claim_fraud_reasons",
                    "updated_at",
                ]
            )
            raise ClaimBlockedByFraudError(
                "This claim has been flagged for staff review due to elevated risk signals. "
                "Please wait for an administrator to review and clear the claim before retrying.",
                score=fraud_score,
                level=fraud_level,
                reasons=fraud_reasons,
            )

    with transaction.atomic():
        locked = _get_locked_match(match.pk)
        if locked.status != Match.Status.SUGGESTED:
            raise WorkflowValidationError(
                f"Cannot claim a match with status '{locked.status}'."
            )
        if (
            locked.lost_report.status != Report.Status.OPEN
            or locked.found_report.status != Report.Status.OPEN
        ):
            raise WorkflowValidationError("Both reports must be OPEN to submit a claim.")

        conflict = (
            Match.objects.filter(status__in=Match.ACTIVE_CLAIM_STATUSES)
            .filter(Q(lost_report=locked.lost_report) | Q(found_report=locked.found_report))
            .exclude(pk=locked.pk)
            .exists()
        )
        if conflict:
            raise WorkflowValidationError(
                "One of the reports already has an active recovery claim in progress."
            )

        locked.claim_answer = cleaned_answer
        locked.claim_requested_at = timezone.now()
        locked.claim_fraud_score = current.claim_fraud_score
        locked.claim_fraud_level = current.claim_fraud_level
        locked.claim_fraud_reasons = current.claim_fraud_reasons
        locked.status = Match.Status.CLAIM_REQUESTED
        locked.save(
            update_fields=[
                "claim_answer",
                "claim_requested_at",
                "claim_fraud_score",
                "claim_fraud_level",
                "claim_fraud_reasons",
                "status",
                "updated_at",
            ]
        )

        locked.lost_report.status = Report.Status.CLAIM_PENDING
        locked.lost_report.save(update_fields=["status", "updated_at"])
        locked.found_report.status = Report.Status.CLAIM_PENDING
        locked.found_report.save(update_fields=["status", "updated_at"])

        warning_suffix = ""
        if locked.claim_fraud_level == FraudLevel.MEDIUM and locked.claim_fraud_reasons:
            warning_suffix = (
                " Caution: heuristic checks noted: " + "; ".join(locked.claim_fraud_reasons)
            )

        create_notification(
            recipient=locked.found_report.reporter,
            match=locked,
            notification_type=Notification.NotificationType.CLAIM_REQUESTED,
            title=f"New claim on '{locked.found_report.title}'",
            message=(
                f"A user has claimed your found report '{locked.found_report.title}' and "
                f"answered your verification question. Please review their answer.{warning_suffix}"
            ),
        )
        return locked


def respond_to_claim(match: Match, user: AbstractBaseUser, decision: str) -> Match:
    """Allow the FOUND report owner to accept or reject a CLAIM_REQUESTED match."""
    _ensure_authenticated(user)
    normalized_decision = (decision or "").strip().lower()
    if normalized_decision not in ("accept", "reject"):
        raise WorkflowValidationError("Decision must be either 'accept' or 'reject'.")

    with transaction.atomic():
        current = _get_locked_match(match.pk)
        if current.found_report.reporter_id != user.id:
            raise WorkflowPermissionError("Only the finder can accept or reject this claim.")
        if current.status != Match.Status.CLAIM_REQUESTED:
            raise WorkflowValidationError(
                f"Cannot respond to a claim with status '{current.status}'."
            )
        if (
            current.lost_report.status != Report.Status.CLAIM_PENDING
            or current.found_report.status != Report.Status.CLAIM_PENDING
        ):
            raise WorkflowValidationError("Both reports must be in CLAIM_PENDING state.")

        if normalized_decision == "accept":
            current.status = Match.Status.APPROVED
            current.save(update_fields=["status", "updated_at"])
            create_notification(
                recipient=current.lost_report.reporter,
                match=current,
                notification_type=Notification.NotificationType.CLAIM_ACCEPTED,
                title=f"Claim accepted for '{current.found_report.title}'",
                message=(
                    "The finder accepted your verification answer! Please provide contact "
                    "consent so you can coordinate physical handover."
                ),
            )
        else:
            current.status = Match.Status.REJECTED_BY_FINDER
            current.save(update_fields=["status", "updated_at"])
            current.lost_report.status = Report.Status.OPEN
            current.lost_report.save(update_fields=["status", "updated_at"])
            current.found_report.status = Report.Status.OPEN
            current.found_report.save(update_fields=["status", "updated_at"])
            create_notification(
                recipient=current.lost_report.reporter,
                match=current,
                notification_type=Notification.NotificationType.CLAIM_REJECTED,
                title=f"Claim rejected for '{current.found_report.title}'",
                message=(
                    "The finder rejected your verification answer. Both reports have been "
                    "returned to OPEN status."
                ),
            )
        return current


def give_contact_consent(
    match: Match,
    user: AbstractBaseUser,
    consent: bool,
    contact_note: str = "",
) -> Match:
    """Record a participant's independent consent to share contact details."""
    _ensure_authenticated(user)
    cleaned_note = (contact_note or "").strip()

    with transaction.atomic():
        current = _get_locked_match(match.pk)
        is_owner = _ensure_participant(current, user)

        if current.status != Match.Status.APPROVED:
            raise WorkflowValidationError(
                f"Contact consent can only be updated while status is APPROVED (current: '{current.status}')."
            )

        if is_owner:
            current.owner_contact_consent = bool(consent)
            current.owner_contact_note = cleaned_note
            other_recipient = current.found_report.reporter
            actor_label = "The owner"
            update_fields = ["owner_contact_consent", "owner_contact_note", "updated_at"]
        else:
            current.finder_contact_consent = bool(consent)
            current.finder_contact_note = cleaned_note
            other_recipient = current.lost_report.reporter
            actor_label = "The finder"
            update_fields = ["finder_contact_consent", "finder_contact_note", "updated_at"]

        both_consented = current.owner_contact_consent and current.finder_contact_consent
        if both_consented:
            current.status = Match.Status.CONTACT_SHARED
            update_fields.append("status")

        current.save(update_fields=update_fields)

        if both_consented:
            for participant in (current.lost_report.reporter, current.found_report.reporter):
                create_notification(
                    recipient=participant,
                    match=current,
                    notification_type=Notification.NotificationType.CONTACT_SHARED,
                    title=f"Contact details shared for '{current.found_report.title}'",
                    message=(
                        "Both participants have consented to share contact information. "
                        "You can now view contact details and arrange physical handover."
                    ),
                )
        elif consent:
            create_notification(
                recipient=other_recipient,
                match=current,
                notification_type=Notification.NotificationType.CONTACT_CONSENT_RECEIVED,
                title=f"Contact consent received for '{current.found_report.title}'",
                message=(
                    f"{actor_label} has agreed to share contact details. "
                    "Provide your consent as well to unlock mutual contact details."
                ),
            )

        return current


def get_shared_contacts(match: Match, user: AbstractBaseUser) -> dict:
    """Return shared contact details only to match participants after mutual consent."""
    _ensure_authenticated(user)
    _ensure_participant(match, user)

    allowed_statuses = (
        Match.Status.CONTACT_SHARED,
        Match.Status.HANDOVER_PENDING,
        Match.Status.COMPLETED,
    )
    if (
        not match.owner_contact_consent
        or not match.finder_contact_consent
        or match.status not in allowed_statuses
    ):
        raise WorkflowPermissionError(
            "Contact details are inaccessible until both participants provide consent."
        )

    return {
        "owner": {
            "username": match.lost_report.reporter.username,
            "email": match.lost_report.reporter.email,
            "contact_note": match.owner_contact_note,
        },
        "finder": {
            "username": match.found_report.reporter.username,
            "email": match.found_report.reporter.email,
            "contact_note": match.finder_contact_note,
        },
    }


def mark_handover(match: Match, user: AbstractBaseUser) -> Match:
    """Allow the FOUND report owner to mark the item as physically handed over."""
    _ensure_authenticated(user)
    with transaction.atomic():
        current = _get_locked_match(match.pk)
        if current.found_report.reporter_id != user.id:
            raise WorkflowPermissionError("Only the finder can mark the item as handed over.")
        if current.status != Match.Status.CONTACT_SHARED:
            raise WorkflowValidationError(
                f"Item can only be marked handed over from CONTACT_SHARED (current: '{current.status}')."
            )

        current.finder_handed_over_at = timezone.now()
        current.status = Match.Status.HANDOVER_PENDING
        current.save(update_fields=["finder_handed_over_at", "status", "updated_at"])

        create_notification(
            recipient=current.lost_report.reporter,
            match=current,
            notification_type=Notification.NotificationType.HANDOVER_MARKED,
            title=f"Handover marked for '{current.found_report.title}'",
            message=(
                "The finder has marked the item as handed over. "
                "Please confirm receipt once you have the item."
            ),
        )
        return current


def confirm_receipt(match: Match, user: AbstractBaseUser) -> Match:
    """Allow the LOST report owner to confirm physical receipt and complete recovery."""
    _ensure_authenticated(user)
    with transaction.atomic():
        current = _get_locked_match(match.pk)
        if current.lost_report.reporter_id != user.id:
            raise WorkflowPermissionError("Only the lost-item owner can confirm receipt.")
        if current.status != Match.Status.HANDOVER_PENDING:
            raise WorkflowValidationError(
                f"Receipt can only be confirmed from HANDOVER_PENDING (current: '{current.status}')."
            )

        now = timezone.now()
        current.owner_received_at = now
        current.status = Match.Status.COMPLETED
        current.save(update_fields=["owner_received_at", "status", "updated_at"])

        current.lost_report.status = Report.Status.RESOLVED
        current.lost_report.save(update_fields=["status", "updated_at"])
        current.found_report.status = Report.Status.RESOLVED
        current.found_report.save(update_fields=["status", "updated_at"])

        Match.objects.filter(status=Match.Status.SUGGESTED).filter(
            Q(lost_report=current.lost_report) | Q(found_report=current.found_report)
        ).exclude(pk=current.pk).update(
            status=Match.Status.CANCELLED,
            updated_at=now,
        )

        create_notification(
            recipient=current.found_report.reporter,
            match=current,
            notification_type=Notification.NotificationType.RECOVERY_COMPLETED,
            title=f"Recovery completed for '{current.found_report.title}'",
            message=(
                "The owner confirmed receipt of the item. This recovery is now marked COMPLETED."
            ),
        )
        return current


def cancel_match(match: Match, user: AbstractBaseUser) -> Match:
    """Allow either participant to cancel an active claim before HANDOVER_PENDING."""
    _ensure_authenticated(user)
    with transaction.atomic():
        current = _get_locked_match(match.pk)
        is_owner = _ensure_participant(current, user)

        if current.status not in Match.CANCELLABLE_STATUSES:
            raise WorkflowValidationError(
                f"Cannot cancel a match with status '{current.status}'. "
                "Cancellations after handover require staff intervention."
            )

        current.status = Match.Status.CANCELLED
        current.save(update_fields=["status", "updated_at"])

        current.lost_report.status = Report.Status.OPEN
        current.lost_report.save(update_fields=["status", "updated_at"])
        current.found_report.status = Report.Status.OPEN
        current.found_report.save(update_fields=["status", "updated_at"])

        other_recipient = (
            current.found_report.reporter if is_owner else current.lost_report.reporter
        )
        actor_label = "The owner" if is_owner else "The finder"
        create_notification(
            recipient=other_recipient,
            match=current,
            notification_type=Notification.NotificationType.CLAIM_CANCELLED,
            title=f"Claim cancelled for '{current.found_report.title}'",
            message=(
                f"{actor_label} cancelled the active claim. Both reports have been restored to OPEN."
            ),
        )
        return current
