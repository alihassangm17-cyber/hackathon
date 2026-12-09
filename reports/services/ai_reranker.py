"""Optional AI reranking interface (disabled by default; deterministic fallback)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from reports.models import Report


def rerank_candidates(
    source_report: Report,
    candidate_results: list[dict],
) -> dict:
    """
    Placeholder extension point for future Gemini AI semantic reranking.

    Future integration rules:
    1. Receive only top 3-5 shortlisted deterministic candidates.
    2. Never override hard eligibility gates or establish ownership.
    3. Never send private verification questions/answers, contact details,
       or sensitive category images (DOCUMENTS, PAYMENT_CARDS, CASH, WALLETS).
    4. Fall back to deterministic ranking whenever unavailable.

    Currently returns the deterministic candidate ordering unchanged.
    """
    return {
        "candidates": list(candidate_results),
        "ai_enabled": False,
        "status": "AI reranker is not configured; using deterministic ranking.",
        "source_report_id": getattr(source_report, "pk", None),
        "semantic_notes": [],
    }
