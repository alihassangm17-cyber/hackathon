"""Database models for Trackify."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class FraudLevel(models.TextChoices):
    """Heuristic risk levels for reports and claims."""

    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"


class Report(models.Model):
    """Lost or found item report submitted by an authenticated user."""

    class ReportType(models.TextChoices):
        LOST = "LOST", "Lost"
        FOUND = "FOUND", "Found"

    class Category(models.TextChoices):
        ELECTRONICS = "ELECTRONICS", "Electronics & Gadgets"
        BAGS = "BAGS", "Bags & Luggage"
        WALLETS = "WALLETS", "Wallets & Purses"
        DOCUMENTS = "DOCUMENTS", "Documents & Identification"
        PAYMENT_CARDS = "PAYMENT_CARDS", "Bank & Payment Cards"
        CASH = "CASH", "Cash & Money"
        JEWELRY = "JEWELRY", "Jewelry & Ornaments"
        WATCHES = "WATCHES", "Watches & Wearables"
        CLOTHING = "CLOTHING", "Clothing"
        FOOTWEAR = "FOOTWEAR", "Shoes & Footwear"
        KEYS = "KEYS", "Keys & Keychains"
        BOOKS = "BOOKS", "Books & Notebooks"
        STATIONERY = "STATIONERY", "Stationery & School Supplies"
        EYEWEAR = "EYEWEAR", "Eyeglasses & Sunglasses"
        ACCESSORIES = "ACCESSORIES", "Personal Accessories"
        SPORTS_EQUIPMENT = "SPORTS_EQUIPMENT", "Sports Equipment"
        MUSICAL_INSTRUMENTS = "MUSICAL_INSTRUMENTS", "Musical Instruments"
        TOOLS = "TOOLS", "Tools & Equipment"
        HOUSEHOLD_ITEMS = "HOUSEHOLD_ITEMS", "Household Items"
        TOYS = "TOYS", "Toys & Games"
        MEDICAL_AIDS = "MEDICAL_AIDS", "Medical Aids & Mobility Accessories"
        OTHER = "OTHER", "Other Belongings"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLAIM_PENDING = "CLAIM_PENDING", "Claim Pending"
        RESOLVED = "RESOLVED", "Resolved"

    id = models.BigAutoField(primary_key=True)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reports",
    )
    report_type = models.CharField(max_length=10, choices=ReportType.choices)
    title = models.CharField(max_length=150)
    description = models.TextField()
    category = models.CharField(max_length=30, choices=Category.choices)
    item_subcategory = models.CharField(max_length=100, blank=True, default="")
    custom_category = models.CharField(max_length=100, blank=True, default="")
    brand_model = models.CharField(max_length=120, blank=True, default="")
    color = models.CharField(max_length=80, blank=True, default="")
    material = models.CharField(max_length=80, blank=True, default="")
    distinctive_features = models.TextField(blank=True, default="")
    location = models.CharField(max_length=200)
    event_datetime = models.DateTimeField()
    image = models.ImageField(
        upload_to="report_images/%Y/%m/",
        blank=True,
        null=True,
    )
    verification_question = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    image_hash = models.CharField(max_length=16, blank=True, default="")
    image_phash = models.CharField(max_length=16, blank=True, default="")
    image_hist = models.JSONField(blank=True, null=True)
    is_feed_visible = models.BooleanField(default=True)
    show_image_in_feed = models.BooleanField(default=False)
    fraud_score = models.PositiveIntegerField(default=0)
    fraud_level = models.CharField(
        max_length=10,
        choices=FraudLevel.choices,
        default=FraudLevel.LOW,
    )
    fraud_reasons = models.JSONField(default=list, blank=True)
    fraud_reviewed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["report_type", "status", "category"]),
            models.Index(fields=["report_type", "status", "is_feed_visible", "-created_at"]),
            models.Index(fields=["reporter", "created_at"]),
            models.Index(fields=["event_datetime"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["fraud_level", "fraud_reviewed"]),
            models.Index(fields=["image_hash"]),
        ]

    def __str__(self) -> str:
        return f"[{self.report_type}] {self.title} (#{self.pk})"

    @property
    def is_sensitive_category(self) -> bool:
        """Return True for categories containing sensitive identity or financial items."""
        return self.category in {self.Category.DOCUMENTS, self.Category.PAYMENT_CARDS}

    @property
    def display_category(self) -> str:
        """Return human-readable category label including custom_category for OTHER."""
        if self.category == self.Category.OTHER and (self.custom_category or "").strip():
            return f"Other: {self.custom_category.strip()}"
        return self.get_category_display()

    @property
    def is_eligible_for_matching(self) -> bool:
        """Return True if report is OPEN and cleared of HIGH fraud."""
        if self.status != self.Status.OPEN:
            return False
        return not (self.fraud_level == FraudLevel.HIGH and not self.fraud_reviewed)

    def clean(self) -> None:
        """Validate report constraints, custom category, and verification question rules."""
        super().clean()
        errors: dict[str, str] = {}

        if not (self.title or "").strip():
            errors["title"] = "Title is required."
        if not (self.description or "").strip():
            errors["description"] = "Description is required."
        if not (self.category or "").strip():
            errors["category"] = "Category is required."
        if self.category == self.Category.OTHER and not (self.custom_category or "").strip():
            errors["custom_category"] = (
                "Please specify the item category when selecting Other Belongings."
            )
        if not (self.location or "").strip():
            errors["location"] = "Location is required."

        if self.event_datetime is None:
            errors["event_datetime"] = "Event date and time are required."
        else:
            if timezone.is_naive(self.event_datetime):
                errors["event_datetime"] = "Event date and time must be timezone-aware."
            elif self.event_datetime > timezone.now():
                errors["event_datetime"] = "Event date and time cannot be in the future."

        question = (self.verification_question or "").strip()
        if self.report_type == self.ReportType.FOUND and not question:
            errors["verification_question"] = (
                "Found reports must include a verification question for the owner."
            )
        elif self.report_type == self.ReportType.LOST and question:
            errors["verification_question"] = (
                "Lost reports cannot include a verification question."
            )

        if errors:
            raise ValidationError(errors)


class Match(models.Model):
    """Potential match and recovery workflow record linking one LOST and one FOUND report."""

    class MatchLevel(models.TextChoices):
        STRONG = "STRONG", "Strong"
        POSSIBLE = "POSSIBLE", "Possible"
        REVIEW = "REVIEW", "Review"

    class Status(models.TextChoices):
        SUGGESTED = "SUGGESTED", "Suggested"
        CLAIM_REQUESTED = "CLAIM_REQUESTED", "Claim Requested"
        APPROVED = "APPROVED", "Approved"
        CONTACT_SHARED = "CONTACT_SHARED", "Contact Shared"
        HANDOVER_PENDING = "HANDOVER_PENDING", "Handover Pending"
        COMPLETED = "COMPLETED", "Completed"
        REJECTED_BY_OWNER = "REJECTED_BY_OWNER", "Rejected by Owner"
        REJECTED_BY_FINDER = "REJECTED_BY_FINDER", "Rejected by Finder"
        CANCELLED = "CANCELLED", "Cancelled"

    ACTIVE_CLAIM_STATUSES = (
        Status.CLAIM_REQUESTED,
        Status.APPROVED,
        Status.CONTACT_SHARED,
        Status.HANDOVER_PENDING,
    )

    CANCELLABLE_STATUSES = (
        Status.CLAIM_REQUESTED,
        Status.APPROVED,
        Status.CONTACT_SHARED,
    )

    id = models.BigAutoField(primary_key=True)
    lost_report = models.ForeignKey(
        Report,
        on_delete=models.CASCADE,
        related_name="lost_matches",
    )
    found_report = models.ForeignKey(
        Report,
        on_delete=models.CASCADE,
        related_name="found_matches",
    )
    score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
    )
    match_level = models.CharField(max_length=10, choices=MatchLevel.choices)
    attribute_scores = models.JSONField(default=dict, blank=True)
    matching_reasons = models.JSONField(default=list, blank=True)
    confidence_note = models.CharField(max_length=100, blank=True, default="")
    evidence_coverage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    coverage_label = models.CharField(max_length=35, blank=True, default="")
    conflicts = models.JSONField(default=list, blank=True)
    conflict_penalty = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.SUGGESTED,
    )
    claim_answer = models.TextField(blank=True, default="")
    claim_requested_at = models.DateTimeField(blank=True, null=True)
    claim_fraud_score = models.PositiveIntegerField(default=0)
    claim_fraud_level = models.CharField(
        max_length=10,
        choices=FraudLevel.choices,
        default=FraudLevel.LOW,
    )
    claim_fraud_reasons = models.JSONField(default=list, blank=True)
    claim_fraud_reviewed = models.BooleanField(default=False)
    owner_contact_consent = models.BooleanField(default=False)
    finder_contact_consent = models.BooleanField(default=False)
    owner_contact_note = models.TextField(blank=True, default="")
    finder_contact_note = models.TextField(blank=True, default="")
    finder_handed_over_at = models.DateTimeField(blank=True, null=True)
    owner_received_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "-evidence_coverage", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["lost_report", "found_report"],
                name="unique_lost_found_match",
            ),
            models.CheckConstraint(
                condition=~Q(lost_report=F("found_report")),
                name="match_different_reports",
            ),
        ]
        indexes = [
            models.Index(fields=["lost_report", "status"]),
            models.Index(fields=["found_report", "status"]),
            models.Index(fields=["status", "score"]),
        ]

    def __str__(self) -> str:
        return f"Match #{self.pk}: Lost #{self.lost_report_id} <-> Found #{self.found_report_id} ({self.score}%)"

    def clean(self) -> None:
        """Enforce report types, distinct reporters, and score bounds."""
        super().clean()
        errors: dict[str, str] = {}

        if self.lost_report_id and self.found_report_id:
            if self.lost_report_id == self.found_report_id:
                errors["found_report"] = "Lost and found reports must be different."
            else:
                if self.lost_report.report_type != Report.ReportType.LOST:
                    errors["lost_report"] = "lost_report must have type LOST."
                if self.found_report.report_type != Report.ReportType.FOUND:
                    errors["found_report"] = "found_report must have type FOUND."
                if self.lost_report.reporter_id == self.found_report.reporter_id:
                    errors["found_report"] = "Lost and found reports must belong to different users."

        if self.score is not None and (self.score < Decimal("0.00") or self.score > Decimal("100.00")):
            errors["score"] = "Score must be between 0 and 100."

        if errors:
            raise ValidationError(errors)


class Notification(models.Model):
    """Database-backed in-app notification tied to a Match event."""

    class NotificationType(models.TextChoices):
        MATCH_FOUND = "MATCH_FOUND", "Match Found"
        CLAIM_REQUESTED = "CLAIM_REQUESTED", "Claim Requested"
        CLAIM_ACCEPTED = "CLAIM_ACCEPTED", "Claim Accepted"
        CLAIM_REJECTED = "CLAIM_REJECTED", "Claim Rejected"
        CONTACT_CONSENT_RECEIVED = "CONTACT_CONSENT_RECEIVED", "Contact Consent Received"
        CONTACT_SHARED = "CONTACT_SHARED", "Contact Shared"
        HANDOVER_MARKED = "HANDOVER_MARKED", "Handover Marked"
        RECOVERY_COMPLETED = "RECOVERY_COMPLETED", "Recovery Completed"
        CLAIM_CANCELLED = "CLAIM_CANCELLED", "Claim Cancelled"

    id = models.BigAutoField(primary_key=True)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    match = models.ForeignKey(
        Match,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    notification_type = models.CharField(
        max_length=30,
        choices=NotificationType.choices,
    )
    title = models.CharField(max_length=180)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "match", "notification_type"],
                name="unique_notification_per_match_event",
            ),
        ]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"Notification #{self.pk} ({self.notification_type}) -> {self.recipient}"
