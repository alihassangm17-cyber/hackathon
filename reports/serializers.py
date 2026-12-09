"""DRF serializers for authentication, reports, matches, and notifications."""

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from reports.models import Match, Notification, Report
from reports.services.feed import can_display_feed_image
from reports.services.images import validate_uploaded_image

User = get_user_model()


class UserSafeSerializer(serializers.ModelSerializer):
    """Publicly safe user representation (never exposes password hashes)."""

    class Meta:
        model = User
        fields = ("id", "username", "email", "date_joined")
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    """Validate and register a new Trackify user with unique email and Django password rules."""

    username = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate_username(self, value: str) -> str:
        cleaned = value.strip()
        if User.objects.filter(username=cleaned).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return cleaned

    def validate_email(self, value: str) -> str:
        cleaned = value.strip().lower()
        if User.objects.filter(email__iexact=cleaned).exists():
            raise serializers.ValidationError("A user with this email address already exists.")
        return cleaned

    def validate(self, attrs):
        user_stub = User(username=attrs["username"], email=attrs["email"])
        try:
            validate_password(attrs["password"], user=user_stub)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
        )


class LoginSerializer(serializers.Serializer):
    """Authenticate an existing user by username and password."""

    username = serializers.CharField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate(self, attrs):
        user = authenticate(
            request=self.context.get("request"),
            username=attrs["username"],
            password=attrs["password"],
        )
        if not user:
            raise serializers.ValidationError("Invalid username or password.")
        if not user.is_active:
            raise serializers.ValidationError("This account is inactive.")
        attrs["user"] = user
        return attrs


class ReportSerializer(serializers.ModelSerializer):
    """Full private Report serializer for the report owner or staff."""

    reporter_username = serializers.CharField(source="reporter.username", read_only=True)
    display_category = serializers.CharField(read_only=True)
    is_sensitive_category = serializers.BooleanField(read_only=True)

    class Meta:
        model = Report
        fields = (
            "id",
            "reporter_username",
            "report_type",
            "title",
            "description",
            "category",
            "item_subcategory",
            "custom_category",
            "display_category",
            "is_sensitive_category",
            "brand_model",
            "color",
            "material",
            "distinctive_features",
            "location",
            "event_datetime",
            "image",
            "verification_question",
            "status",
            "image_hash",
            "image_phash",
            "is_feed_visible",
            "show_image_in_feed",
            "fraud_score",
            "fraud_level",
            "fraud_reasons",
            "fraud_reviewed",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "reporter_username",
            "display_category",
            "is_sensitive_category",
            "status",
            "image_hash",
            "image_phash",
            "fraud_score",
            "fraud_level",
            "fraud_reasons",
            "fraud_reviewed",
            "created_at",
            "updated_at",
        )


class ReportCreateSerializer(serializers.ModelSerializer):
    """Validate Report creation inputs via REST API."""

    class Meta:
        model = Report
        fields = (
            "report_type",
            "title",
            "description",
            "category",
            "item_subcategory",
            "custom_category",
            "brand_model",
            "color",
            "material",
            "distinctive_features",
            "location",
            "event_datetime",
            "image",
            "is_feed_visible",
            "show_image_in_feed",
            "verification_question",
        )

    def validate_event_datetime(self, value):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        if value > timezone.now():
            raise serializers.ValidationError("Event date and time cannot be in the future.")
        return value

    def validate_image(self, value):
        if value is None:
            return None
        try:
            return validate_uploaded_image(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc

    def validate(self, attrs):
        report_type = attrs.get("report_type")
        category = attrs.get("category")
        custom_cat = (attrs.get("custom_category") or "").strip()
        question = (attrs.get("verification_question") or "").strip()

        if category == Report.Category.OTHER and not custom_cat:
            raise serializers.ValidationError(
                {"custom_category": "Please specify a custom category when selecting OTHER."}
            )
        if category != Report.Category.OTHER:
            attrs["custom_category"] = ""

        if report_type == Report.ReportType.FOUND and not question:
            raise serializers.ValidationError(
                {"verification_question": "Found reports must include a verification question."}
            )
        if report_type == Report.ReportType.LOST and question:
            raise serializers.ValidationError(
                {"verification_question": "Lost reports cannot include a verification question."}
            )
        return attrs


class ReportMatchSummarySerializer(serializers.ModelSerializer):
    """Safe item summary embedded inside Match serializers (hides reporter private details)."""

    display_category = serializers.CharField(read_only=True)
    is_sensitive_category = serializers.BooleanField(read_only=True)

    class Meta:
        model = Report
        fields = (
            "id",
            "report_type",
            "title",
            "description",
            "category",
            "item_subcategory",
            "custom_category",
            "display_category",
            "is_sensitive_category",
            "brand_model",
            "color",
            "material",
            "distinctive_features",
            "location",
            "event_datetime",
            "image",
            "verification_question",
            "status",
            "created_at",
        )
        read_only_fields = fields


class LostOwnerMatchSerializer(serializers.ModelSerializer):
    """Match serializer tailored for the LOST report owner."""

    lost_report = ReportMatchSummarySerializer(read_only=True)
    found_report = ReportMatchSummarySerializer(read_only=True)

    class Meta:
        model = Match
        fields = (
            "id",
            "lost_report",
            "found_report",
            "score",
            "match_level",
            "attribute_scores",
            "matching_reasons",
            "confidence_note",
            "evidence_coverage",
            "coverage_label",
            "conflicts",
            "conflict_penalty",
            "status",
            "claim_answer",
            "claim_requested_at",
            "claim_fraud_level",
            "claim_fraud_reasons",
            "owner_contact_consent",
            "finder_contact_consent",
            "owner_contact_note",
            "finder_handed_over_at",
            "owner_received_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class FinderMatchSerializer(serializers.ModelSerializer):
    """Match serializer tailored for the FOUND report owner (finder)."""

    lost_report = ReportMatchSummarySerializer(read_only=True)
    found_report = ReportMatchSummarySerializer(read_only=True)

    class Meta:
        model = Match
        fields = (
            "id",
            "lost_report",
            "found_report",
            "score",
            "match_level",
            "attribute_scores",
            "matching_reasons",
            "confidence_note",
            "evidence_coverage",
            "coverage_label",
            "conflicts",
            "conflict_penalty",
            "status",
            "claim_answer",
            "claim_requested_at",
            "claim_fraud_score",
            "claim_fraud_level",
            "claim_fraud_reasons",
            "owner_contact_consent",
            "finder_contact_consent",
            "finder_contact_note",
            "finder_handed_over_at",
            "owner_received_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class StaffMatchSerializer(serializers.ModelSerializer):
    """Full Match serializer for authorized staff review."""

    lost_report = ReportSerializer(read_only=True)
    found_report = ReportSerializer(read_only=True)

    class Meta:
        model = Match
        fields = (
            "id",
            "lost_report",
            "found_report",
            "score",
            "match_level",
            "attribute_scores",
            "matching_reasons",
            "confidence_note",
            "evidence_coverage",
            "coverage_label",
            "conflicts",
            "conflict_penalty",
            "status",
            "claim_answer",
            "claim_requested_at",
            "claim_fraud_score",
            "claim_fraud_level",
            "claim_fraud_reasons",
            "claim_fraud_reviewed",
            "owner_contact_consent",
            "finder_contact_consent",
            "finder_handed_over_at",
            "owner_received_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ClaimActionSerializer(serializers.Serializer):
    """Input payload to claim a suggested match."""

    answer = serializers.CharField(help_text="Answer to the finder's verification question.")


class RespondActionSerializer(serializers.Serializer):
    """Input payload for the finder to accept or reject a claim."""

    decision = serializers.ChoiceField(choices=["accept", "reject"])


class ContactConsentActionSerializer(serializers.Serializer):
    """Input payload for a participant to submit contact sharing consent."""

    consent = serializers.BooleanField()
    contact_note = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Optional phone, WhatsApp, or meeting preference note.",
    )


class FeedLostReportSerializer(serializers.ModelSerializer):
    """
    Safe public LOST report serializer for the Discovery Feed API.
    Never exposes reporter contact details, verification questions, fraud metadata, or blocked images.
    """

    display_category = serializers.CharField(read_only=True)
    feed_image_url = serializers.SerializerMethodField()
    is_own_report = serializers.SerializerMethodField()
    ai_relevance = serializers.SerializerMethodField()

    class Meta:
        model = Report
        fields = (
            "id",
            "report_type",
            "title",
            "description",
            "category",
            "display_category",
            "item_subcategory",
            "custom_category",
            "brand_model",
            "color",
            "material",
            "distinctive_features",
            "location",
            "event_datetime",
            "created_at",
            "feed_image_url",
            "is_own_report",
            "ai_relevance",
        )
        read_only_fields = fields

    def get_ai_relevance(self, obj: Report):
        return getattr(obj, "_ai_relevance", None)

    def get_feed_image_url(self, obj: Report) -> str | None:
        if not can_display_feed_image(obj):
            return None
        request = self.context.get("request")
        if request is not None:
            return request.build_absolute_uri(obj.image.url)
        return obj.image.url

    def get_is_own_report(self, obj: Report) -> bool:
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and obj.reporter_id == user.id)


class NotificationSerializer(serializers.ModelSerializer):
    """In-app notification serializer."""

    class Meta:
        model = Notification
        fields = (
            "id",
            "match",
            "notification_type",
            "title",
            "message",
            "is_read",
            "created_at",
        )
        read_only_fields = fields
