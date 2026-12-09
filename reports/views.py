"""Django template views for Trackify web interface."""

from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from reports.categories import (
    CATEGORY_GUIDANCE,
    CATEGORY_SUBCATEGORY_SUGGESTIONS,
)
from reports.forms import (
    ClaimForm,
    ContactConsentForm,
    ReportForm,
    TrackifyAuthenticationForm,
    TrackifyRegistrationForm,
)
from reports.models import FraudLevel, Match, Notification, Report
from reports.services.ai_reranker import is_gemini_configured
from reports.services.feed import (
    can_display_feed_image,
    get_eligible_lost_feed_queryset,
    rerank_feed_page,
    search_lost_feed,
)
from reports.services.notifications import (
    get_unread_count,
    mark_all_notifications_read,
    mark_notification_read,
)
from reports.services.workflow import (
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


def home_view(request):
    """Render the public Trackify landing page."""
    return render(request, "home.html")


def register_view(request):
    """Register a new user account via session auth."""
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        form = TrackifyRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Welcome to Trackify, {user.username}!")
            return redirect("dashboard")
    else:
        form = TrackifyRegistrationForm()

    return render(request, "registration/register.html", {"form": form})


class TrackifyLoginView(LoginView):
    """Session login view."""

    template_name = "registration/login.html"
    authentication_form = TrackifyAuthenticationForm
    redirect_authenticated_user = True


class TrackifyLogoutView(LogoutView):
    """Session logout view."""

    next_page = "home"


@login_required
def dashboard_view(request):
    """Display live database statistics, recent reports, and recovery activity."""
    user = request.user
    user_reports = Report.objects.filter(reporter=user)

    authorized_matches = Match.objects.filter(
        Q(lost_report__reporter=user)
        | (
            Q(found_report__reporter=user)
            & ~Q(status__in=[Match.Status.SUGGESTED, Match.Status.REJECTED_BY_OWNER])
        )
    ).select_related("lost_report", "found_report")

    stats = {
        "total_reports": user_reports.count(),
        "lost_reports": user_reports.filter(report_type=Report.ReportType.LOST).count(),
        "found_reports": user_reports.filter(report_type=Report.ReportType.FOUND).count(),
        "potential_matches": Match.objects.filter(
            lost_report__reporter=user,
            status=Match.Status.SUGGESTED,
        ).count(),
        "claims_awaiting_response": Match.objects.filter(
            Q(lost_report__reporter=user) | Q(found_report__reporter=user),
            status=Match.Status.CLAIM_REQUESTED,
        ).count(),
        "unread_notifications": get_unread_count(user),
        "completed_recoveries": authorized_matches.filter(status=Match.Status.COMPLETED).count(),
    }

    context = {
        "stats": stats,
        "recent_reports": user_reports[:5],
        "recent_matches": authorized_matches.order_by("-updated_at")[:5],
    }
    return render(request, "dashboard.html", context)


@login_required
def report_create_view(request):
    """Create a new LOST or FOUND report, assess fraud, and display generated suggestions."""
    found_for_report = None
    found_for_id = request.GET.get("found_for") or request.POST.get("found_for")
    if found_for_id and str(found_for_id).isdigit():
        found_for_report = (
            get_eligible_lost_feed_queryset()
            .exclude(reporter=request.user)
            .filter(pk=int(found_for_id))
            .first()
        )

    if request.method == "POST":
        form = ReportForm(request.POST, request.FILES)
        if form.is_valid():
            report = form.save(commit=False)
            report.reporter = request.user
            saved_report, suggestions, matching_error = submit_report(report)

            if saved_report.fraud_level == FraudLevel.HIGH and not saved_report.fraud_reviewed:
                messages.warning(
                    request,
                    "Your report was saved, but it was flagged for staff review before matching can run.",
                )
            elif matching_error:
                messages.warning(request, matching_error)
            else:
                messages.success(
                    request,
                    f"Report submitted! Found {len(suggestions)} potential match suggestion(s).",
                )

            return render(
                request,
                "reports/report_submitted.html",
                {
                    "report": saved_report,
                    "suggestions": suggestions,
                    "matching_error": matching_error,
                },
            )
    else:
        initial = {}
        if found_for_report is not None:
            initial = {
                "report_type": Report.ReportType.FOUND,
                "category": found_for_report.category,
                "item_subcategory": found_for_report.item_subcategory,
                "custom_category": found_for_report.custom_category,
                "title": found_for_report.title,
            }
        form = ReportForm(initial=initial)

    return render(
        request,
        "reports/report_form.html",
        {
            "form": form,
            "found_for_report": found_for_report,
            "subcategory_suggestions": CATEGORY_SUBCATEGORY_SUGGESTIONS,
            "category_guidance": CATEGORY_GUIDANCE,
        },
    )


def protected_media_view(request, path: str):
    """Serve uploaded report photographs only to authenticated authorized users."""
    if not request.user or not request.user.is_authenticated:
        return HttpResponseForbidden("Authentication is required to access report media.")

    report = Report.objects.filter(image=path).select_related("reporter").first()
    if report is None:
        raise Http404("Report image not found.")

    user = request.user
    authorized = user.is_staff or report.reporter_id == user.id
    if not authorized and can_display_feed_image(report):
        authorized = True
    if not authorized:
        if report.report_type == Report.ReportType.FOUND:
            authorized = Match.objects.filter(
                found_report=report,
                lost_report__reporter=user,
            ).exists()
        else:
            authorized = (
                Match.objects.filter(
                    lost_report=report,
                    found_report__reporter=user,
                )
                .exclude(status__in=[Match.Status.SUGGESTED, Match.Status.REJECTED_BY_OWNER])
                .exists()
            )

    if not authorized:
        return HttpResponseForbidden("You are not authorized to view this report photograph.")

    media_root = Path(settings.MEDIA_ROOT).resolve()
    target_path = (media_root / path).resolve()
    if media_root not in target_path.parents or not target_path.is_file():
        raise Http404("Image file not found on disk.")

    return FileResponse(target_path.open("rb"))


@login_required
def lost_feed_view(request):
    """Searchable, filterable, paginated Lost Items Discovery Feed with optional AI assist."""
    filtered_qs, ai_expansion = search_lost_feed(request.GET)

    paginator = Paginator(filtered_qs, 12)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    page_reports, relevance_by_id = rerank_feed_page(list(page_obj.object_list), request.GET)

    feed_items = [
        {
            "report": item,
            "show_image": can_display_feed_image(item),
            "is_own_report": item.reporter_id == request.user.id,
            "ai_relevance": relevance_by_id.get(item.pk),
        }
        for item in page_reports
    ]

    preserved_params = request.GET.copy()
    preserved_params.pop("page", None)
    active_query = preserved_params.urlencode()

    has_active_filters = any(
        (request.GET.get(k) or "").strip()
        for k in (
            "q",
            "category",
            "subcategory",
            "brand_model",
            "color",
            "location",
            "date_from",
            "date_to",
        )
    )

    context = {
        "page_obj": page_obj,
        "feed_items": feed_items,
        "categories": Report.Category.choices,
        "filters": {
            "q": request.GET.get("q", ""),
            "category": request.GET.get("category", ""),
            "subcategory": request.GET.get("subcategory", ""),
            "brand_model": request.GET.get("brand_model", ""),
            "color": request.GET.get("color", ""),
            "location": request.GET.get("location", ""),
            "date_from": request.GET.get("date_from", ""),
            "date_to": request.GET.get("date_to", ""),
            "ordering": request.GET.get("ordering", "-created_at"),
        },
        "active_query": active_query,
        "has_active_filters": has_active_filters,
        "ai_configured": is_gemini_configured(),
        "ai_enabled_for_query": request.GET.get("ai") != "0" and is_gemini_configured(),
        "ai_expansion": ai_expansion,
    }
    return render(request, "feed/lost_feed.html", context)


@login_required
def lost_feed_detail_view(request, report_id: int):
    """Safe community detail page for an active feed-eligible LOST report."""
    report = get_object_or_404(get_eligible_lost_feed_queryset(), pk=report_id)
    back_query = (request.GET.get("back") or "").strip()
    return render(
        request,
        "feed/lost_feed_detail.html",
        {
            "report": report,
            "show_image": can_display_feed_image(report),
            "is_own_report": report.reporter_id == request.user.id,
            "back_query": back_query,
        },
    )


@login_required
def my_reports_view(request):
    """List the authenticated user's own reports ordered newest first."""
    reports = Report.objects.filter(reporter=request.user).order_by("-created_at")
    return render(request, "reports/my_reports.html", {"reports": reports})


def _user_can_view_match(match: Match, user) -> bool:
    if user.is_staff:
        return True
    if match.lost_report.reporter_id == user.id:
        return True
    if match.found_report.reporter_id == user.id:
        return match.status not in (Match.Status.SUGGESTED, Match.Status.REJECTED_BY_OWNER)
    return False


@login_required
def match_list_view(request):
    """Display the user's authorized potential matches and ongoing recoveries."""
    user = request.user
    matches = (
        Match.objects.filter(
            Q(lost_report__reporter=user)
            | (
                Q(found_report__reporter=user)
                & ~Q(status__in=[Match.Status.SUGGESTED, Match.Status.REJECTED_BY_OWNER])
            )
        )
        .select_related("lost_report", "found_report")
        .order_by("-score", "created_at")
    )
    return render(request, "matches/match_list.html", {"matches": matches})


@login_required
def match_detail_view(request, pk: int):
    """Display match details and only the workflow actions permitted for current user & state."""
    match = get_object_or_404(
        Match.objects.select_related(
            "lost_report",
            "lost_report__reporter",
            "found_report",
            "found_report__reporter",
        ),
        pk=pk,
    )
    if not _user_can_view_match(match, request.user):
        raise PermissionDenied("You do not have permission to view this match.")

    is_owner = match.lost_report.reporter_id == request.user.id
    is_finder = match.found_report.reporter_id == request.user.id

    shared_contacts = None
    if (is_owner or is_finder) and match.owner_contact_consent and match.finder_contact_consent:
        try:
            shared_contacts = get_shared_contacts(match, request.user)
        except WorkflowError:
            shared_contacts = None

    can_claim = (
        is_owner
        and match.status == Match.Status.SUGGESTED
        and match.lost_report.status == Report.Status.OPEN
        and match.found_report.status == Report.Status.OPEN
    )
    can_decline = is_owner and match.status == Match.Status.SUGGESTED
    can_respond = is_finder and match.status == Match.Status.CLAIM_REQUESTED
    can_give_owner_consent = is_owner and match.status == Match.Status.APPROVED
    can_give_finder_consent = is_finder and match.status == Match.Status.APPROVED
    can_mark_handover = is_finder and match.status == Match.Status.CONTACT_SHARED
    can_confirm_receipt = is_owner and match.status == Match.Status.HANDOVER_PENDING
    can_cancel = (is_owner or is_finder) and match.status in Match.CANCELLABLE_STATUSES

    show_claim_answer = (is_finder or is_owner or request.user.is_staff) and bool(match.claim_answer)

    context = {
        "match": match,
        "is_owner": is_owner,
        "is_finder": is_finder,
        "shared_contacts": shared_contacts,
        "show_claim_answer": show_claim_answer,
        "can_claim": can_claim,
        "can_decline": can_decline,
        "can_respond": can_respond,
        "can_give_owner_consent": can_give_owner_consent,
        "can_give_finder_consent": can_give_finder_consent,
        "can_mark_handover": can_mark_handover,
        "can_confirm_receipt": can_confirm_receipt,
        "can_cancel": can_cancel,
        "claim_form": ClaimForm(),
        "consent_form": ContactConsentForm(),
    }
    return render(request, "matches/match_detail.html", context)


@login_required
@require_POST
def match_claim_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    form = ClaimForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Please provide an answer to the verification question.")
        return redirect("match-detail", pk=pk)
    try:
        claim_match(match, request.user, form.cleaned_data["answer"])
        messages.success(request, "Claim submitted! The finder has been notified to review your answer.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_decline_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    try:
        decline_match(match, request.user)
        messages.info(request, "Match suggestion declined.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_respond_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    decision = request.POST.get("decision", "")
    try:
        updated = respond_to_claim(match, request.user, decision)
        if updated.status == Match.Status.APPROVED:
            messages.success(request, "Claim approved! Provide your contact consent to share details.")
        else:
            messages.info(request, "Claim rejected. Both reports have been returned to OPEN.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_contact_consent_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    form = ContactConsentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Please check the consent box to share contact details.")
        return redirect("match-detail", pk=pk)
    try:
        updated = give_contact_consent(
            match,
            request.user,
            consent=form.cleaned_data["consent"],
            contact_note=form.cleaned_data.get("contact_note", ""),
        )
        if updated.status == Match.Status.CONTACT_SHARED:
            messages.success(request, "Both participants consented! Contact details are now visible below.")
        else:
            messages.success(request, "Your contact consent has been saved. Waiting for the other participant.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_handover_mark_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    try:
        mark_handover(match, request.user)
        messages.success(request, "Item marked as handed over! Waiting for owner receipt confirmation.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_handover_confirm_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    try:
        confirm_receipt(match, request.user)
        messages.success(request, "Receipt confirmed! Recovery is now COMPLETED and both reports are RESOLVED.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
@require_POST
def match_cancel_view(request, pk: int):
    match = get_object_or_404(Match.objects.select_related("lost_report", "found_report"), pk=pk)
    try:
        cancel_match(match, request.user)
        messages.info(request, "Claim cancelled. Both reports have been restored to OPEN.")
    except WorkflowError as exc:
        messages.error(request, exc.message)
    return redirect("match-detail", pk=pk)


@login_required
def notification_list_view(request):
    """Display all in-app notifications for the current user."""
    notifications = Notification.objects.filter(recipient=request.user).select_related("match").order_by("-created_at")
    return render(request, "notifications/notification_list.html", {"notifications": notifications})


@login_required
@require_POST
def notification_mark_read_view(request, pk: int):
    notification = get_object_or_404(Notification, pk=pk)
    mark_notification_read(notification, request.user)
    return redirect("notifications")


@login_required
@require_POST
def notification_mark_all_read_view(request):
    mark_all_notifications_read(request.user)
    messages.success(request, "All notifications marked as read.")
    return redirect("notifications")
