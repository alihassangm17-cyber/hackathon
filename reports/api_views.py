"""REST API views for Trackify."""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import filters, generics, status
from rest_framework.authtoken.models import Token
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from reports.models import Match, Notification, Report
from reports.permissions import (
    IsAuthorizedMatchViewer,
    IsNotificationRecipient,
    IsReporterOrStaff,
)
from reports.serializers import (
    ClaimActionSerializer,
    ContactConsentActionSerializer,
    FeedLostReportSerializer,
    FinderMatchSerializer,
    LoginSerializer,
    LostOwnerMatchSerializer,
    NotificationSerializer,
    RegisterSerializer,
    ReportCreateSerializer,
    ReportSerializer,
    RespondActionSerializer,
    StaffMatchSerializer,
    UserSafeSerializer,
)
from reports.services.feed import (
    rerank_feed_page,
    search_lost_feed,
)
from reports.services.notifications import (
    mark_all_notifications_read,
    mark_notification_read,
)
from reports.services.workflow import (
    ClaimBlockedByFraudError,
    WorkflowError,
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


def _get_match_serializer_class(match: Match, user):
    if match.lost_report.reporter_id == user.id:
        return LostOwnerMatchSerializer
    if match.found_report.reporter_id == user.id:
        return FinderMatchSerializer
    return StaffMatchSerializer


def _serialize_match_for_user(match: Match, user, request=None) -> dict:
    serializer_cls = _get_match_serializer_class(match, user)
    return serializer_cls(match, context={"request": request}).data


def _workflow_error_response(exc: WorkflowError) -> Response:
    payload: dict = {"detail": exc.message}
    if isinstance(exc, ClaimBlockedByFraudError):
        payload["fraud_score"] = exc.fraud_score
        payload["fraud_level"] = exc.fraud_level
        payload["fraud_reasons"] = exc.fraud_reasons
    return Response(payload, status=exc.status_code)


class RegisterAPIView(APIView):
    """Register a new user account and return a DRF authentication token."""

    permission_classes = [AllowAny]

    @extend_schema(
        request=RegisterSerializer,
        responses={
            201: OpenApiResponse(description="User created and DRF token returned."),
            400: OpenApiResponse(description="Validation error."),
        },
        examples=[
            OpenApiExample(
                "Register example",
                value={
                    "username": "ali_student",
                    "email": "ali@university.edu",
                    "password": "StrongPass!2026",
                },
            )
        ],
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token.key,
                "user": UserSafeSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginAPIView(APIView):
    """Authenticate an existing user and return a DRF token."""

    permission_classes = [AllowAny]

    @extend_schema(
        request=LoginSerializer,
        responses={
            200: OpenApiResponse(description="Authentication succeeded; token returned."),
            400: OpenApiResponse(description="Invalid credentials."),
        },
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token.key,
                "user": UserSafeSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutAPIView(APIView):
    """Delete the current user's DRF authentication token."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={200: OpenApiResponse(description="Token deleted.")},
    )
    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response({"detail": "Logged out successfully."}, status=status.HTTP_200_OK)


class ReportListCreateAPIView(generics.ListCreateAPIView):
    """List current user's reports or create a new report with fraud check & matching."""

    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ["report_type", "category", "status", "fraud_level"]
    ordering_fields = ["created_at", "event_datetime"]
    ordering = ["-created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Report.objects.none()
        return Report.objects.filter(reporter=self.request.user).order_by("-created_at")

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ReportCreateSerializer
        return ReportSerializer

    @extend_schema(
        request=ReportCreateSerializer,
        responses={201: ReportSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = ReportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        report = Report(
            reporter=request.user,
            **serializer.validated_data,
        )
        saved_report, matches, matching_error = submit_report(report)

        serialized_suggestions = [
            _serialize_match_for_user(m, request.user, request=request) for m in matches
        ]
        response_data = {
            "report": ReportSerializer(saved_report, context={"request": request}).data,
            "suggestions": serialized_suggestions,
            "matching_error": matching_error,
        }
        return Response(response_data, status=status.HTTP_201_CREATED)


class MyReportListAPIView(generics.ListAPIView):
    """List the authenticated user's reports ordered newest first."""

    permission_classes = [IsAuthenticated]
    serializer_class = ReportSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Report.objects.none()
        return Report.objects.filter(reporter=self.request.user).order_by("-created_at")


class ReportDetailAPIView(generics.RetrieveAPIView):
    """Retrieve a single report (only accessible to its reporter or staff)."""

    permission_classes = [IsAuthenticated, IsReporterOrStaff]
    serializer_class = ReportSerializer
    queryset = Report.objects.select_related("reporter").all()


class MatchListAPIView(generics.ListAPIView):
    """List authorized matches for the authenticated user."""

    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ["status", "match_level"]
    ordering_fields = ["score", "created_at"]
    ordering = ["-score", "created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Match.objects.none()
        user = self.request.user
        base = Match.objects.select_related(
            "lost_report",
            "lost_report__reporter",
            "found_report",
            "found_report__reporter",
        )
        if user.is_staff:
            return base
        return base.filter(
            Q(lost_report__reporter=user)
            | (
                Q(found_report__reporter=user)
                & ~Q(status__in=[Match.Status.SUGGESTED, Match.Status.REJECTED_BY_OWNER])
            )
        )

    def get_serializer_class(self):
        return LostOwnerMatchSerializer

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        data = [_serialize_match_for_user(match, request.user, request=request) for match in queryset]
        return Response(data)


class MatchDetailAPIView(APIView):
    """Retrieve a single Match using role-appropriate serializer."""

    permission_classes = [IsAuthenticated, IsAuthorizedMatchViewer]

    @extend_schema(responses={200: LostOwnerMatchSerializer})
    def get(self, request, pk: int):
        match = get_object_or_404(
            Match.objects.select_related(
                "lost_report",
                "lost_report__reporter",
                "found_report",
                "found_report__reporter",
            ),
            pk=pk,
        )
        self.check_object_permissions(request, match)
        return Response(_serialize_match_for_user(match, request.user, request=request))


class MatchClaimAPIView(APIView):
    """Submit an ownership verification claim for a suggested match."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ClaimActionSerializer,
        responses={200: LostOwnerMatchSerializer, 400: OpenApiResponse(description="Invalid or blocked claim"), 403: OpenApiResponse(description="Forbidden")},
    )
    def post(self, request, pk: int):
        serializer = ClaimActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = claim_match(match, request.user, serializer.validated_data["answer"])
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchDeclineAPIView(APIView):
    """Decline a suggested match as the lost-item owner."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: LostOwnerMatchSerializer})
    def post(self, request, pk: int):
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = decline_match(match, request.user)
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchRespondAPIView(APIView):
    """Allow the finder to accept or reject a submitted claim."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=RespondActionSerializer, responses={200: FinderMatchSerializer})
    def post(self, request, pk: int):
        serializer = RespondActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = respond_to_claim(match, request.user, serializer.validated_data["decision"])
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchContactConsentAPIView(APIView):
    """Record owner or finder consent to share contact details."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=ContactConsentActionSerializer, responses={200: LostOwnerMatchSerializer})
    def post(self, request, pk: int):
        serializer = ContactConsentActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = give_contact_consent(
                match,
                request.user,
                consent=serializer.validated_data["consent"],
                contact_note=serializer.validated_data.get("contact_note", ""),
            )
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchContactsAPIView(APIView):
    """Retrieve shared contact details after mutual consent."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={
            200: OpenApiResponse(description="Mutual contact details."),
            403: OpenApiResponse(description="Not authorized or consent incomplete."),
        }
    )
    def get(self, request, pk: int):
        match = get_object_or_404(
            Match.objects.select_related(
                "lost_report",
                "lost_report__reporter",
                "found_report",
                "found_report__reporter",
            ),
            pk=pk,
        )
        try:
            contacts = get_shared_contacts(match, request.user)
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(contacts)


class MatchHandoverMarkAPIView(APIView):
    """Allow the finder to mark the item as physically handed over."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: FinderMatchSerializer})
    def post(self, request, pk: int):
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = mark_handover(match, request.user)
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchHandoverConfirmAPIView(APIView):
    """Allow the lost-item owner to confirm physical receipt and complete recovery."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: LostOwnerMatchSerializer})
    def post(self, request, pk: int):
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = confirm_receipt(match, request.user)
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class MatchCancelAPIView(APIView):
    """Allow either participant to cancel an active claim before handover."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: LostOwnerMatchSerializer})
    def post(self, request, pk: int):
        match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
        try:
            updated = cancel_match(match, request.user)
        except WorkflowError as exc:
            return _workflow_error_response(exc)
        return Response(_serialize_match_for_user(updated, request.user, request=request))


class NotificationListAPIView(generics.ListAPIView):
    """List in-app notifications belonging to the authenticated user."""

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Notification.objects.none()
        return Notification.objects.filter(recipient=self.request.user).order_by("-created_at")


class NotificationMarkReadAPIView(APIView):
    """Mark a single notification as read."""

    permission_classes = [IsAuthenticated, IsNotificationRecipient]

    @extend_schema(request=None, responses={200: NotificationSerializer})
    def post(self, request, pk: int):
        notification = get_object_or_404(Notification, pk=pk)
        self.check_object_permissions(request, notification)
        updated = mark_notification_read(notification, request.user)
        return Response(NotificationSerializer(updated).data)


class NotificationMarkAllReadAPIView(APIView):
    """Mark all unread notifications for the authenticated user as read."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: OpenApiResponse(description="All marked read.")})
    def post(self, request):
        count = mark_all_notifications_read(request.user)
        return Response({"marked_read": count})


class LostFeedPagination(PageNumberPagination):
    """Paginated response configuration for the Lost Items Discovery Feed API."""

    page_size = 12
    page_size_query_param = "page_size"
    max_page_size = 50


class LostFeedListAPIView(generics.ListAPIView):
    """Searchable, paginated Lost Items Discovery Feed returning safe public report fields."""

    permission_classes = [IsAuthenticated]
    serializer_class = FeedLostReportSerializer
    pagination_class = LostFeedPagination

    @extend_schema(
        parameters=[
            OpenApiParameter("q", str, description="Keyword search across item fields"),
            OpenApiParameter("category", str, description="Canonical category code"),
            OpenApiParameter("subcategory", str, description="Item subcategory filter"),
            OpenApiParameter("brand_model", str, description="Brand/manufacturer filter"),
            OpenApiParameter("color", str, description="Color filter"),
            OpenApiParameter("location", str, description="Location filter"),
            OpenApiParameter("date_from", str, description="Lost event date from (YYYY-MM-DD)"),
            OpenApiParameter("date_to", str, description="Lost event date to (YYYY-MM-DD)"),
            OpenApiParameter(
                "ordering",
                str,
                description="Sort order: '-created_at' (default) or 'created_at'",
            ),
            OpenApiParameter(
                "ai",
                str,
                description="Set '0' to disable Gemini AI semantic search/reranking for this request",
            ),
        ]
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Report.objects.none()
        qs, _ = search_lost_feed(self.request.query_params)
        return qs

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            reranked, _ = rerank_feed_page(list(page), request.query_params)
            serializer = self.get_serializer(reranked, many=True)
            return self.get_paginated_response(serializer.data)
        reranked, _ = rerank_feed_page(list(queryset), request.query_params)
        serializer = self.get_serializer(reranked, many=True)
        return Response(serializer.data)
