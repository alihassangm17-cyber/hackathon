"""Shared queryset, filtering, and privacy rules for the Lost Items Discovery Feed."""

from __future__ import annotations

from datetime import date

from django.db.models import Q, QuerySet

from reports.models import FraudLevel, Report

FEED_HIDDEN_IMAGE_CATEGORIES = frozenset(
    {
        Report.Category.DOCUMENTS,
        Report.Category.PAYMENT_CARDS,
        Report.Category.CASH,
        Report.Category.WALLETS,
    }
)


def can_display_feed_image(report: Report) -> bool:
    """
    Return True only if an uploaded photograph is safe and consented for feed display.
    Images for DOCUMENTS, PAYMENT_CARDS, CASH, and WALLETS are never displayed in the feed.
    """
    if report.report_type != Report.ReportType.LOST:
        return False
    if report.status != Report.Status.OPEN:
        return False
    if not report.is_feed_visible or not report.show_image_in_feed:
        return False
    if report.fraud_level == FraudLevel.HIGH and not report.fraud_reviewed:
        return False
    if not report.image:
        return False
    return report.category not in FEED_HIDDEN_IMAGE_CATEGORIES


def get_eligible_lost_feed_queryset() -> QuerySet[Report]:
    """Return active, feed-visible, non-HIGH-fraud LOST reports."""
    return (
        Report.objects.filter(
            report_type=Report.ReportType.LOST,
            status=Report.Status.OPEN,
            is_feed_visible=True,
        )
        .exclude(fraud_level=FraudLevel.HIGH, fraud_reviewed=False)
        .order_by("-created_at")
    )


def _parse_iso_date(raw_value: str | None) -> date | None:
    if not raw_value:
        return None
    try:
        return date.fromisoformat(raw_value.strip())
    except ValueError:
        return None


def filter_lost_feed_queryset(queryset: QuerySet[Report], params) -> QuerySet[Report]:
    """Apply ORM-level search, attribute filters, date bounds, and sorting."""
    q = (params.get("q") or "").strip()
    if q:
        queryset = queryset.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(category__icontains=q)
            | Q(item_subcategory__icontains=q)
            | Q(custom_category__icontains=q)
            | Q(brand_model__icontains=q)
            | Q(color__icontains=q)
            | Q(material__icontains=q)
            | Q(distinctive_features__icontains=q)
            | Q(location__icontains=q)
        )

    category = (params.get("category") or "").strip()
    valid_categories = {choice for choice, _ in Report.Category.choices}
    if category in valid_categories:
        queryset = queryset.filter(category=category)

    subcategory = (params.get("subcategory") or "").strip()
    if subcategory:
        queryset = queryset.filter(item_subcategory__icontains=subcategory)

    brand_model = (params.get("brand_model") or "").strip()
    if brand_model:
        queryset = queryset.filter(brand_model__icontains=brand_model)

    color = (params.get("color") or "").strip()
    if color:
        queryset = queryset.filter(color__icontains=color)

    location = (params.get("location") or "").strip()
    if location:
        queryset = queryset.filter(location__icontains=location)

    date_from = _parse_iso_date(params.get("date_from"))
    if date_from is not None:
        queryset = queryset.filter(event_datetime__date__gte=date_from)

    date_to = _parse_iso_date(params.get("date_to"))
    if date_to is not None:
        queryset = queryset.filter(event_datetime__date__lte=date_to)

    ordering = (params.get("ordering") or "-created_at").strip()
    if ordering in ("created_at", "oldest"):
        queryset = queryset.order_by("created_at")
    else:
        queryset = queryset.order_by("-created_at")

    return queryset
