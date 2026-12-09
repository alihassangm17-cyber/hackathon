"""Service layer exports for the reports application."""

from reports.services.fraud import (
    apply_report_fraud_assessment,
    evaluate_claim_fraud,
    evaluate_report_fraud,
)
from reports.services.images import (
    calculate_color_histogram,
    calculate_dhash,
    calculate_photo_similarity,
    hamming_distance,
    validate_uploaded_image,
)
from reports.services.matching import generate_matches_for_report, normalize_text
from reports.services.notifications import (
    create_notification,
    get_unread_count,
    mark_all_notifications_read,
    mark_notification_read,
)
from reports.services.workflow import (
    ClaimBlockedByFraudError,
    WorkflowError,
    WorkflowPermissionError,
    WorkflowValidationError,
    cancel_match,
    claim_match,
    confirm_receipt,
    decline_match,
    get_shared_contacts,
    give_contact_consent,
    mark_handover,
    respond_to_claim,
    submit_report,
)

__all__ = [
    "ClaimBlockedByFraudError",
    "WorkflowError",
    "WorkflowPermissionError",
    "WorkflowValidationError",
    "apply_report_fraud_assessment",
    "calculate_color_histogram",
    "calculate_dhash",
    "calculate_photo_similarity",
    "cancel_match",
    "claim_match",
    "confirm_receipt",
    "create_notification",
    "decline_match",
    "evaluate_claim_fraud",
    "evaluate_report_fraud",
    "generate_matches_for_report",
    "get_shared_contacts",
    "get_unread_count",
    "give_contact_consent",
    "hamming_distance",
    "mark_all_notifications_read",
    "mark_handover",
    "mark_notification_read",
    "normalize_text",
    "respond_to_claim",
    "submit_report",
    "validate_uploaded_image",
]
