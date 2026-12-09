"""Gemini AI integration for semantic matching reranking and discovery feed search."""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import Any

import requests
from django.conf import settings

from reports.categories import EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY
from reports.models import Report

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_AI_RERANK_CANDIDATES = 5
MAX_AI_IMAGE_BYTES = 1_500_000

# Never send photographs of identity, financial, cash, or wallet items to external AI.
AI_BLOCKED_IMAGE_CATEGORIES = frozenset(
    {
        Report.Category.DOCUMENTS,
        Report.Category.PAYMENT_CARDS,
        Report.Category.CASH,
        Report.Category.WALLETS,
    }
)


def is_gemini_configured() -> bool:
    """Return True when Gemini AI integration is enabled and an API key is configured."""
    return bool(
        getattr(settings, "GEMINI_ENABLED", False)
        and (getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    )


def _get_gemini_model() -> str:
    return (getattr(settings, "GEMINI_MODEL", "") or "gemini-3.5-flash-lite").strip()


def _call_gemini_json(parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Execute a Gemini generateContent call requesting JSON output with safe error fallback."""
    if not is_gemini_configured():
        return None

    api_key = settings.GEMINI_API_KEY.strip()
    model = _get_gemini_model()
    timeout = int(getattr(settings, "GEMINI_TIMEOUT_SECONDS", 12))
    url = f"{GEMINI_API_BASE}/{model}:generateContent"

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    try:
        response = requests.post(
            url,
            headers={
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        logger.warning("Gemini API request failed: %s", exc.__class__.__name__)
        return None

    if response.status_code != 200:
        logger.warning("Gemini API returned non-200 status: %s", response.status_code)
        return None

    try:
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
    except (ValueError, KeyError, IndexError, TypeError):
        logger.warning("Gemini API returned malformed JSON payload.")
        return None

    return parsed if isinstance(parsed, dict) else None


def _sanitize_report_for_ai(report: Report) -> dict[str, Any]:
    """Return strictly non-sensitive descriptive fields (no user, contact, verification, or fraud data)."""
    return {
        "report_id": report.pk,
        "report_type": report.report_type,
        "category": report.category,
        "display_category": report.display_category,
        "item_subcategory": report.item_subcategory,
        "custom_category": report.custom_category,
        "title": report.title,
        "description": report.description,
        "brand_model": report.brand_model,
        "color": report.color,
        "material": report.material,
        "distinctive_features": report.distinctive_features,
        "location": report.location,
    }


def _maybe_load_safe_image_part(report: Report) -> dict[str, Any] | None:
    """Load inline base64 image ONLY for non-sensitive categories when enabled."""
    if not report.image:
        return None
    if report.category in AI_BLOCKED_IMAGE_CATEGORIES:
        return None
    if not EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY.get(report.category, False):
        return None

    try:
        img_path = Path(report.image.path)
        if not img_path.is_file() or img_path.stat().st_size > MAX_AI_IMAGE_BYTES:
            return None
        ext = img_path.suffix.lower()
        mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
        mime_type = mime_map.get(ext)
        if not mime_type:
            return None
        encoded = base64.b64encode(img_path.read_bytes()).decode("ascii")
        return {"inlineData": {"mimeType": mime_type, "data": encoded}}
    except (OSError, ValueError, NotImplementedError):
        return None


def rerank_candidates(
    source_report: Report,
    candidate_results: list[dict],
) -> dict:
    """
    Use Gemini AI to semantically evaluate and rerank the top 3-5 deterministic candidates.

    Guardrails:
    - Never overrides hard eligibility gates or deterministic Match thresholds.
    - Never establishes ownership (returns supporting/contradicting evidence only).
    - Never sends verification questions/answers, contact info, or sensitive category images.
    - Falls back cleanly to deterministic ranking whenever disabled or unavailable.
    """
    if not candidate_results or not is_gemini_configured():
        return {
            "candidates": list(candidate_results),
            "ai_enabled": False,
            "status": "AI reranker is not configured; using deterministic ranking.",
            "source_report_id": getattr(source_report, "pk", None),
            "semantic_notes": [],
        }

    shortlist = list(candidate_results[:MAX_AI_RERANK_CANDIDATES])
    tail = list(candidate_results[MAX_AI_RERANK_CANDIDATES:])
    is_source_lost = source_report.report_type == Report.ReportType.LOST

    candidate_payloads: list[dict[str, Any]] = []
    image_parts: list[dict[str, Any]] = []

    source_img_part = _maybe_load_safe_image_part(source_report)
    if source_img_part is not None:
        image_parts.append({"text": f"Source report #{source_report.pk} image:"})
        image_parts.append(source_img_part)

    for item in shortlist:
        target_report = item["found_report"] if is_source_lost else item["lost_report"]
        candidate_payloads.append(
            {
                "candidate_report": _sanitize_report_for_ai(target_report),
                "deterministic_score": float(item["score"]),
                "evidence_coverage": float(item["evidence_coverage"]),
                "deterministic_conflicts": list(item.get("conflicts", [])),
            }
        )
        cand_img_part = _maybe_load_safe_image_part(target_report)
        if cand_img_part is not None and source_img_part is not None:
            image_parts.append({"text": f"Candidate report #{target_report.pk} image:"})
            image_parts.append(cand_img_part)

    prompt = (
        "You are an assistant for a university Lost & Found matching platform. "
        "Compare the source item report against each shortlisted candidate report. "
        "Do NOT declare or assume ownership. Provide objective semantic assessment only.\n\n"
        f"Source Report:\n{json.dumps(_sanitize_report_for_ai(source_report))}\n\n"
        f"Shortlisted Candidates:\n{json.dumps(candidate_payloads)}\n\n"
        "Return valid JSON with this exact schema:\n"
        "{\n"
        '  "evaluations": [\n'
        "    {\n"
        '      "candidate_report_id": <int>,\n'
        '      "semantic_score": <number 0-100>,\n'
        '      "supporting_evidence": [<short strings>],\n'
        '      "contradictions": [<short strings>],\n'
        '      "summary": "<one concise sentence>"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    parts: list[dict[str, Any]] = [{"text": prompt}, *image_parts]
    ai_json = _call_gemini_json(parts)
    if not ai_json or not isinstance(ai_json.get("evaluations"), list):
        return {
            "candidates": list(candidate_results),
            "ai_enabled": True,
            "status": "Gemini AI unavailable; fell back to deterministic ranking.",
            "source_report_id": getattr(source_report, "pk", None),
            "semantic_notes": [],
        }

    eval_by_id: dict[int, dict[str, Any]] = {}
    for entry in ai_json["evaluations"]:
        if not isinstance(entry, dict):
            continue
        cid = entry.get("candidate_report_id")
        if isinstance(cid, int):
            eval_by_id[cid] = entry

    model_name = _get_gemini_model()
    semantic_notes: list[str] = []
    scored_shortlist: list[tuple[tuple[float, float, Any], dict[str, Any]]] = []

    for item in shortlist:
        target_report = item["found_report"] if is_source_lost else item["lost_report"]
        det_score = float(item["score"])
        cov = float(item["evidence_coverage"])
        tie = item["tie_breaker"]

        ev = eval_by_id.get(target_report.pk)
        if ev is not None:
            try:
                sem_score = max(0.0, min(100.0, float(ev.get("semantic_score", det_score))))
            except (TypeError, ValueError):
                sem_score = det_score
            supporting = [str(s)[:160] for s in (ev.get("supporting_evidence") or [])[:4]]
            contradictions = [str(s)[:160] for s in (ev.get("contradictions") or [])[:4]]
            summary = str(ev.get("summary") or "")[:240]

            item["attribute_scores"]["ai_assessment"] = {
                "model": model_name,
                "semantic_score": round(sem_score, 2),
                "supporting_evidence": supporting,
                "contradictions": contradictions,
                "summary": summary,
            }
            if summary:
                semantic_notes.append(f"#{target_report.pk}: {summary}")
            blended_rank = 0.65 * det_score + 0.35 * sem_score
        else:
            blended_rank = det_score

        scored_shortlist.append(((-blended_rank, -cov, tie), item))

    scored_shortlist.sort(key=lambda pair: pair[0])
    reranked_shortlist = [pair[1] for pair in scored_shortlist]

    return {
        "candidates": reranked_shortlist + tail,
        "ai_enabled": True,
        "status": f"Reranked top {len(reranked_shortlist)} candidate(s) with {model_name}.",
        "source_report_id": getattr(source_report, "pk", None),
        "semantic_notes": semantic_notes,
    }


def expand_feed_search_query(query_text: str) -> dict[str, Any]:
    """
    Use Gemini AI to expand a Discovery Feed search query into synonyms and likely categories.
    Never accesses private user data; falls back cleanly to empty expansion.
    """
    cleaned = (query_text or "").strip()
    if len(cleaned) < 2 or not is_gemini_configured():
        return {
            "ai_enabled": False,
            "keywords": [],
            "suggested_categories": [],
        }

    valid_categories = [choice for choice, _ in Report.Category.choices]
    prompt = (
        "You help users search a Lost & Found database. Given the search query below, "
        "generate up to 6 concise single-word or two-word synonyms/related item terms "
        "(for example, 'spectacles' -> ['eyeglasses', 'glasses', 'frames'], 'billfold' -> ['wallet', 'purse']), "
        "and up to 2 matching category codes from this exact list:\n"
        f"{json.dumps(valid_categories)}\n\n"
        f"Search Query: {json.dumps(cleaned)}\n\n"
        'Return JSON: {"keywords": ["..."], "suggested_categories": ["..."]}'
    )

    ai_json = _call_gemini_json([{"text": prompt}])
    if not ai_json:
        return {
            "ai_enabled": True,
            "keywords": [],
            "suggested_categories": [],
        }

    raw_keywords = ai_json.get("keywords") or []
    keywords: list[str] = []
    for kw in raw_keywords:
        if isinstance(kw, str):
            token = kw.strip()
            if 2 <= len(token) <= 40 and token.lower() != cleaned.lower():
                keywords.append(token)
        if len(keywords) >= 6:
            break

    valid_set = set(valid_categories)
    raw_cats = ai_json.get("suggested_categories") or []
    suggested_categories = [
        c for c in raw_cats if isinstance(c, str) and c in valid_set
    ][:2]

    return {
        "ai_enabled": True,
        "keywords": keywords,
        "suggested_categories": suggested_categories,
    }


def rerank_feed_items(query_text: str, reports: list[Report]) -> dict[str, Any]:
    """
    Use Gemini AI to score semantic relevance of a page of eligible LOST feed items for `query_text`.
    Receives only sanitized public report fields (no emails, verification questions, or images).
    """
    cleaned = (query_text or "").strip()
    if len(cleaned) < 2 or not reports or not is_gemini_configured():
        return {
            "ai_enabled": False,
            "reports": reports,
            "relevance_by_id": {},
        }

    items_payload = [_sanitize_report_for_ai(r) for r in reports[:12]]
    prompt = (
        "You rank active Lost & Found community reports by semantic relevance to a user's search query. "
        f"User Search Query: {json.dumps(cleaned)}\n\n"
        f"Lost Reports:\n{json.dumps(items_payload)}\n\n"
        "Return JSON:\n"
        '{"rankings": [{"report_id": <int>, "relevance_score": <number 0-100>, "reason": "<short reason>"}]}'
    )

    ai_json = _call_gemini_json([{"text": prompt}])
    if not ai_json or not isinstance(ai_json.get("rankings"), list):
        return {
            "ai_enabled": True,
            "reports": reports,
            "relevance_by_id": {},
        }

    relevance_by_id: dict[int, dict[str, Any]] = {}
    for entry in ai_json["rankings"]:
        if not isinstance(entry, dict):
            continue
        rid = entry.get("report_id")
        if isinstance(rid, int):
            try:
                score = max(0.0, min(100.0, float(entry.get("relevance_score", 0.0))))
            except (TypeError, ValueError):
                score = 0.0
            relevance_by_id[rid] = {
                "score": round(score, 1),
                "reason": str(entry.get("reason") or "")[:140],
            }

    if not relevance_by_id:
        return {
            "ai_enabled": True,
            "reports": reports,
            "relevance_by_id": {},
        }

    reranked = sorted(
        reports,
        key=lambda r: (
            -(relevance_by_id.get(r.pk, {}).get("score", 0.0)),
            -r.created_at.timestamp(),
        ),
    )
    return {
        "ai_enabled": True,
        "reports": reranked,
        "relevance_by_id": relevance_by_id,
    }
