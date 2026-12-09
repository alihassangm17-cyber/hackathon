"""Shared queryset, filtering, AI-assisted search, and privacy rules for the Discovery Feed."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db.models import Q, QuerySet

from reports.models import FraudLevel, Report
from reports.services.ai_reranker import (
    expand_feed_search_query,
    is_gemini_configured,
    rerank_feed_items,
)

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


def _build_text_q(term: str) -> Q:
    return (
        Q(title__icontains=term)
        | Q(description__icontains=term)
        | Q(category__icontains=term)
        | Q(item_subcategory__icontains=term)
        | Q(custom_category__icontains=term)
        | Q(brand_model__icontains=term)
        | Q(color__icontains=term)
        | Q(material__icontains=term)
        | Q(distinctive_features__icontains=term)
        | Q(location__icontains=term)
    )


def filter_lost_feed_queryset(
    queryset: QuerySet[Report],
    params,
    ai_expansion: dict[str, Any] | None = None,
) -> QuerySet[Report]:
    """Apply ORM-level search (with optional AI keyword expansion), filters, and sorting."""
    q = (params.get("q") or "").strip()
    if q:
        search_q = _build_text_q(q)
        if ai_expansion:
            for kw in ai_expansion.get("keywords") or []:
                search_q |= _build_text_q(kw)
        queryset = queryset.filter(search_q)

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


def search_lost_feed(params, use_ai: bool = True) -> tuple[QuerySet[Report], dict[str, Any]]:
    """Build filtered feed queryset with optional Gemini query expansion."""
    base_qs = get_eligible_lost_feed_queryset()
    q = (params.get("q") or "").strip()
    ai_requested = use_ai and params.get("ai") != "0" and is_gemini_configured()

    expansion: dict[str, Any] = {
        "ai_enabled": False,
        "keywords": [],
        "suggested_categories": [],
    }
    if q and ai_requested:
        expansion = expand_feed_search_query(q)

    filtered = filter_lost_feed_queryset(base_qs, params, ai_expansion=expansion)
    return filtered, expansion


def rerank_feed_page(
    reports: list[Report],
    params,
    use_ai: bool = True,
) -> tuple[list[Report], dict[int, dict[str, Any]]]:
    """Optionally rerank the current page of feed items by semantic relevance to `q`."""
    q = (params.get("q") or "").strip()
    ai_requested = use_ai and params.get("ai") != "0" and is_gemini_configured()
    if not q or not reports or not ai_requested:
        return reports, {}

    reranked_out = rerank_feed_items(q, reports)
    relevance_by_id = reranked_out.get("relevance_by_id") or {}
    for item in reranked_out["reports"]:
        if item.pk in relevance_by_id:
            item._ai_relevance = relevance_by_id[item.pk]
    return reranked_out["reports"], relevance_by_id
