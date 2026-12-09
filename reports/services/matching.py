"""Trackify 2.0 staged, deterministic, explainable matching and ranking engine."""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any

from django.db import IntegrityError
from django.db.models import QuerySet
from rapidfuzz import fuzz

from reports.models import FraudLevel, Match, Notification, Report
from reports.services.ai_reranker import rerank_candidates
from reports.services.images import calculate_visual_similarity as _images_visual_similarity
from reports.services.notifications import create_notification

logger = logging.getLogger(__name__)

DEFAULT_CANDIDATE_LIMIT = 500
MAX_SUGGESTIONS_PER_REPORT = 10

WEIGHTS: dict[str, int] = {
    "category": 15,
    "subcategory": 10,
    "description": 25,
    "distinctive_features": 15,
    "brand_model": 12,
    "color": 8,
    "material": 5,
    "location": 5,
    "photo": 5,
}
TOTAL_CONFIGURED_WEIGHT = sum(WEIGHTS.values())  # 100

DEFAULT_MATCH_THRESHOLDS: dict[str, float] = {
    "STRONG": 80.0,
    "POSSIBLE": 65.0,
    "REVIEW": 55.0,
}

# Preserve negation words ("not", "without", "no"), numbers, and brand/model tokens.
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "in",
        "on",
        "at",
        "of",
        "to",
        "for",
        "and",
        "or",
        "with",
        "by",
        "from",
        "it",
        "its",
        "my",
        "this",
        "that",
        "near",
        "around",
        "i",
        "lost",
        "found",
    }
)

MULTI_WORD_ALIASES = (
    (re.compile(r"\bnotebook\s+computer\b"), "notebook"),
    (re.compile(r"\bcell\s+phone\b"), "phone"),
    (re.compile(r"\bshoulder\s+bag\b"), "handbag"),
    (re.compile(r"\bschool\s+bag\b"), "backpack"),
    (re.compile(r"\bfinger\s+ring\b"), "ring"),
    (re.compile(r"\bstudent\s+identification\b"), "student id"),
    (re.compile(r"\bdriving\s+license\b"), "driving licence"),
    (re.compile(r"\bdriver\s+license\b"), "driving licence"),
    (re.compile(r"\bidentity\s+card\b"), "id card"),
    (re.compile(r"\bnational\s+id\b"), "id card"),
)

# English + practical Roman Urdu aliases; conservative to avoid false matches.
SINGLE_WORD_SYNONYMS = {
    "laptop": "notebook",
    "grey": "gray",
    "mobile": "phone",
    "smartphone": "phone",
    "purse": "wallet",
    "batwa": "wallet",
    "jewellery": "jewelry",
    "chain": "necklace",
    "haar": "necklace",
    "angoothi": "ring",
    "glasses": "eyeglasses",
    "spectacles": "eyeglasses",
    "chashma": "eyeglasses",
    "ainak": "eyeglasses",
    "wristwatch": "watch",
    "ghari": "watch",
    "trainers": "sneakers",
    "joota": "shoes",
    "jootay": "shoes",
    "chabi": "keys",
    "chabiyan": "keys",
    "kitaab": "book",
    "basta": "bag",
    "thaila": "bag",
    "kapray": "clothing",
    "kagazat": "documents",
    "kala": "black",
    "safed": "white",
    "lal": "red",
    "surkh": "red",
    "neela": "blue",
    "hara": "green",
    "bhoora": "brown",
    "sona": "gold",
    "chandi": "silver",
    "cs": "computer science",
    "dept": "department",
    "lib": "library",
}

CANONICAL_COLOR_GROUPS = {
    "black": "black",
    "charcoal": "black",
    "ebony": "black",
    "white": "white",
    "ivory": "white",
    "cream": "white",
    "gray": "gray",
    "silver": "silver",
    "metallic": "silver",
    "red": "red",
    "crimson": "red",
    "maroon": "red",
    "burgundy": "red",
    "blue": "blue",
    "navy": "blue",
    "sky": "blue",
    "teal": "blue",
    "green": "green",
    "olive": "green",
    "emerald": "green",
    "yellow": "yellow",
    "gold": "gold",
    "golden": "gold",
    "brown": "brown",
    "tan": "brown",
    "beige": "brown",
    "khaki": "brown",
    "orange": "orange",
    "purple": "purple",
    "violet": "purple",
    "pink": "pink",
    "rose": "pink",
}

OPPOSING_FEATURE_PAIRS = (
    ("cracked", "intact"),
    ("broken", "intact"),
    ("scratched", "brand new"),
    ("analog", "digital"),
    ("wired", "wireless"),
    ("hardcover", "paperback"),
    ("leather", "plastic"),
)

NEGATION_TOKENS = frozenset({"no", "not", "without"})
PUNCTUATION_RE = re.compile(r"[^\w\s]")


def normalize_text(text: str, remove_stopwords: bool = True) -> str:
    """Normalize text while preserving numbers, brand/model tokens, and negations."""
    if not text:
        return ""

    cleaned = text.lower().strip()
    cleaned = PUNCTUATION_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    for pattern, replacement in MULTI_WORD_ALIASES:
        cleaned = pattern.sub(replacement, cleaned)

    tokens: list[str] = []
    for raw_token in cleaned.split():
        mapped = SINGLE_WORD_SYNONYMS.get(raw_token, raw_token)
        for sub_token in mapped.split():
            if remove_stopwords and sub_token in STOPWORDS:
                continue
            tokens.append(sub_token)

    return " ".join(tokens)


def determine_match_level(
    score: float,
    thresholds: dict[str, float] | None = None,
) -> str | None:
    """Map numeric similarity score to STRONG, POSSIBLE, REVIEW, or None if below threshold."""
    cfg = thresholds or DEFAULT_MATCH_THRESHOLDS
    if score >= cfg["STRONG"]:
        return Match.MatchLevel.STRONG
    if score >= cfg["POSSIBLE"]:
        return Match.MatchLevel.POSSIBLE
    if score >= cfg["REVIEW"]:
        return Match.MatchLevel.REVIEW
    return None


def retrieve_candidates(report: Report, limit: int = DEFAULT_CANDIDATE_LIMIT) -> QuerySet[Report]:
    """
    Stage 1: Retrieve eligible opposite-type OPEN candidates using indexed ORM filters.
    Processes at most `limit` newest candidates without loading image files from disk.
    """
    if report.status != Report.Status.OPEN:
        return Report.objects.none()
    if report.fraud_level == FraudLevel.HIGH and not report.fraud_reviewed:
        return Report.objects.none()

    is_lost = report.report_type == Report.ReportType.LOST
    opposite_type = Report.ReportType.FOUND if is_lost else Report.ReportType.LOST

    qs = (
        Report.objects.filter(
            report_type=opposite_type,
            status=Report.Status.OPEN,
            category=report.category,
        )
        .exclude(reporter=report.reporter)
        .exclude(fraud_level=FraudLevel.HIGH, fraud_reviewed=False)
        .select_related("reporter")
    )

    if is_lost:
        existing_ids = Match.objects.filter(lost_report=report).values_list(
            "found_report_id", flat=True
        )
        qs = qs.filter(event_datetime__gte=report.event_datetime).exclude(pk__in=existing_ids)
    else:
        existing_ids = Match.objects.filter(found_report=report).values_list(
            "lost_report_id", flat=True
        )
        qs = qs.filter(event_datetime__lte=report.event_datetime).exclude(pk__in=existing_ids)

    return qs.order_by("-created_at")[:limit]


def check_candidate_eligibility(
    lost_report: Report,
    found_report: Report,
    check_existing_match: bool = True,
) -> tuple[bool, str | None]:
    """Stage 2: Enforce hard eligibility gates on a (LOST, FOUND) pair."""
    if lost_report.report_type != Report.ReportType.LOST:
        return False, "lost_report must have type LOST."
    if found_report.report_type != Report.ReportType.FOUND:
        return False, "found_report must have type FOUND."
    if lost_report.reporter_id == found_report.reporter_id:
        return False, "Lost and found reports must belong to different users."
    if lost_report.status != Report.Status.OPEN or found_report.status != Report.Status.OPEN:
        return False, "Both reports must be OPEN."
    if (lost_report.fraud_level == FraudLevel.HIGH and not lost_report.fraud_reviewed) or (
        found_report.fraud_level == FraudLevel.HIGH and not found_report.fraud_reviewed
    ):
        return False, "Uncleared HIGH fraud reports cannot match."
    if found_report.event_datetime < lost_report.event_datetime:
        return False, "Found event cannot precede lost event."
    if (
        check_existing_match
        and lost_report.pk
        and found_report.pk
        and Match.objects.filter(lost_report=lost_report, found_report=found_report).exists()
    ):
        return False, "Match already exists for this report pair."
    return True, None


def evaluate_category_compatibility(lost_report: Report, found_report: Report) -> float | None:
    """
    Stage 3: Verify canonical primary category match or OTHER custom category compatibility.
    Returns category score (0-100) or None if incompatible.
    """
    if lost_report.category != found_report.category:
        return None

    if lost_report.category != Report.Category.OTHER:
        return 100.0

    norm_lost_custom = normalize_text(lost_report.custom_category, remove_stopwords=True)
    norm_found_custom = normalize_text(found_report.custom_category, remove_stopwords=True)
    if not norm_lost_custom or not norm_found_custom:
        return None

    custom_sim = 0.5 * fuzz.token_set_ratio(
        norm_lost_custom, norm_found_custom
    ) + 0.5 * fuzz.token_sort_ratio(norm_lost_custom, norm_found_custom)

    lost_combined = normalize_text(
        f"{lost_report.custom_category} {lost_report.item_subcategory}", remove_stopwords=True
    )
    found_combined = normalize_text(
        f"{found_report.custom_category} {found_report.item_subcategory}", remove_stopwords=True
    )
    combined_sim = 0.5 * fuzz.token_set_ratio(
        lost_combined, found_combined
    ) + 0.5 * fuzz.token_sort_ratio(lost_combined, found_combined)

    if custom_sim < 60.0 and not (custom_sim >= 50.0 and combined_sim >= 65.0):
        return None

    return round(max(custom_sim, combined_sim), 2)


def calculate_text_similarity(lost_report: Report, found_report: Report) -> dict[str, float]:
    """
    Stage 4a: Compute multi-signal description similarity:
    description_score = 0.40 * token_sort_ratio + 0.35 * WRatio + 0.25 * token_set_ratio,
    applying a 0.8 penalty when either normalized title+description has < 4 tokens.
    """
    norm_lost = normalize_text(
        f"{lost_report.title} {lost_report.description}".strip(),
        remove_stopwords=True,
    )
    norm_found = normalize_text(
        f"{found_report.title} {found_report.description}".strip(),
        remove_stopwords=True,
    )

    if not norm_lost or not norm_found:
        description_score = 0.0
    else:
        token_sort = float(fuzz.token_sort_ratio(norm_lost, norm_found))
        w_ratio = float(fuzz.WRatio(norm_lost, norm_found))
        token_set = float(fuzz.token_set_ratio(norm_lost, norm_found))
        description_score = 0.40 * token_sort + 0.35 * w_ratio + 0.25 * token_set

        if len(norm_lost.split()) < 4 or len(norm_found.split()) < 4:
            description_score *= 0.8

    lost_title_sub = normalize_text(
        f"{lost_report.title} {lost_report.item_subcategory}".strip(), remove_stopwords=True
    )
    found_title_sub = normalize_text(
        f"{found_report.title} {found_report.item_subcategory}".strip(), remove_stopwords=True
    )
    if lost_title_sub and found_title_sub:
        title_subcategory_score = 0.5 * fuzz.token_sort_ratio(
            lost_title_sub, found_title_sub
        ) + 0.5 * fuzz.token_set_ratio(lost_title_sub, found_title_sub)
    else:
        title_subcategory_score = 0.0

    return {
        "description_score": round(max(0.0, min(100.0, description_score)), 2),
        "title_subcategory_score": round(max(0.0, min(100.0, title_subcategory_score)), 2),
    }


def _compute_description_score(lost_report: Report, found_report: Report) -> float:
    """Backward-compatible helper returning scalar description similarity."""
    return calculate_text_similarity(lost_report, found_report)["description_score"]


def calculate_attribute_similarity(
    lost_report: Report,
    found_report: Report,
    category_score: float | None = None,
) -> dict[str, Any]:
    """Stage 4b: Compute individual attribute scores (None when optional field missing)."""
    if category_score is None:
        category_score = evaluate_category_compatibility(lost_report, found_report) or 0.0

    text_metrics = calculate_text_similarity(lost_report, found_report)

    scores: dict[str, float | None] = {
        "category": round(float(category_score), 2),
        "subcategory": None,
        "description": text_metrics["description_score"],
        "distinctive_features": None,
        "brand_model": None,
        "color": None,
        "material": None,
        "location": 0.0,
    }

    # Subcategory (optional).
    norm_lost_sub = normalize_text(lost_report.item_subcategory, remove_stopwords=True)
    norm_found_sub = normalize_text(found_report.item_subcategory, remove_stopwords=True)
    if norm_lost_sub and norm_found_sub:
        scores["subcategory"] = round(
            0.5 * float(fuzz.token_sort_ratio(norm_lost_sub, norm_found_sub))
            + 0.5 * float(fuzz.token_set_ratio(norm_lost_sub, norm_found_sub)),
            2,
        )

    # Distinctive features (optional).
    norm_lost_feat = normalize_text(lost_report.distinctive_features, remove_stopwords=True)
    norm_found_feat = normalize_text(found_report.distinctive_features, remove_stopwords=True)
    if norm_lost_feat and norm_found_feat:
        scores["distinctive_features"] = round(
            0.5 * float(fuzz.token_sort_ratio(norm_lost_feat, norm_found_feat))
            + 0.5 * float(fuzz.token_set_ratio(norm_lost_feat, norm_found_feat)),
            2,
        )

    # Brand/model (optional, preserves numbers & brand tokens).
    norm_lost_brand = normalize_text(lost_report.brand_model, remove_stopwords=False)
    norm_found_brand = normalize_text(found_report.brand_model, remove_stopwords=False)
    if norm_lost_brand and norm_found_brand:
        scores["brand_model"] = round(
            0.5 * float(fuzz.ratio(norm_lost_brand, norm_found_brand))
            + 0.5 * float(fuzz.WRatio(norm_lost_brand, norm_found_brand)),
            2,
        )

    # Color (optional).
    norm_lost_color = normalize_text(lost_report.color, remove_stopwords=True)
    norm_found_color = normalize_text(found_report.color, remove_stopwords=True)
    if norm_lost_color and norm_found_color:
        scores["color"] = round(
            0.5 * float(fuzz.ratio(norm_lost_color, norm_found_color))
            + 0.5 * float(fuzz.token_set_ratio(norm_lost_color, norm_found_color)),
            2,
        )

    # Material (optional).
    norm_lost_mat = normalize_text(lost_report.material, remove_stopwords=True)
    norm_found_mat = normalize_text(found_report.material, remove_stopwords=True)
    if norm_lost_mat and norm_found_mat:
        scores["material"] = round(
            0.5 * float(fuzz.ratio(norm_lost_mat, norm_found_mat))
            + 0.5 * float(fuzz.token_set_ratio(norm_lost_mat, norm_found_mat)),
            2,
        )

    # Location (mandatory, campus-alias normalized).
    norm_lost_loc = normalize_text(lost_report.location, remove_stopwords=True)
    norm_found_loc = normalize_text(found_report.location, remove_stopwords=True)
    if norm_lost_loc and norm_found_loc:
        scores["location"] = round(
            0.5 * float(fuzz.token_set_ratio(norm_lost_loc, norm_found_loc))
            + 0.5 * float(fuzz.token_sort_ratio(norm_lost_loc, norm_found_loc)),
            2,
        )

    return {
        "scores": scores,
        "title_subcategory_score": text_metrics["title_subcategory_score"],
    }


def passes_evidence_gate(
    attribute_scores: dict[str, float | None],
    title_subcategory_score: float,
) -> bool:
    """
    Stage 4c: Evidence-based candidate gate.
    Qualifies if at least one holds:
    1. description_score >= 40
    2. brand_model >= 85 and (color >= 70 or distinctive_features >= 70)
    3. distinctive_features >= 80 and title_subcategory_score >= 35
    """
    desc = attribute_scores.get("description") or 0.0
    if desc >= 40.0:
        return True

    brand = attribute_scores.get("brand_model")
    color = attribute_scores.get("color")
    feat = attribute_scores.get("distinctive_features")

    if (
        brand is not None
        and brand >= 85.0
        and ((color is not None and color >= 70.0) or (feat is not None and feat >= 70.0))
    ):
        return True

    return bool(feat is not None and feat >= 80.0 and title_subcategory_score >= 35.0)


def calculate_visual_similarity(lost_report: Report, found_report: Report) -> dict[str, float] | None:
    """Stage 5: Compute perceptual visual similarity when both reports have images."""
    has_both_images = bool(
        (lost_report.image or lost_report.image_hash or getattr(lost_report, "image_phash", ""))
        and (
            found_report.image
            or found_report.image_hash
            or getattr(found_report, "image_phash", "")
        )
    )
    if not has_both_images:
        return None
    return _images_visual_similarity(lost_report, found_report)


def _extract_color_groups(color_text: str) -> set[str]:
    norm = normalize_text(color_text, remove_stopwords=True)
    groups: set[str] = set()
    for token in norm.split():
        if token in CANONICAL_COLOR_GROUPS:
            groups.add(CANONICAL_COLOR_GROUPS[token])
    return groups


def _extract_negated_nouns(text: str) -> set[str]:
    tokens = normalize_text(text, remove_stopwords=False).split()
    negated: set[str] = set()
    for idx, tok in enumerate(tokens[:-1]):
        if tok in NEGATION_TOKENS:
            negated.add(tokens[idx + 1])
    return negated


def detect_conflicts(lost_report: Report, found_report: Report) -> dict[str, Any]:
    """
    Stage 6: Detect clear attribute contradictions without penalizing missing or typo-similar fields.
    Maximum penalties: brand/model (5), color (3), distinctive features (3); total capped at 10.
    """
    penalty = 0.0
    conflicts: list[str] = []

    # 1. Clear brand/model conflict (up to 5 points).
    b_lost = normalize_text(lost_report.brand_model, remove_stopwords=False)
    b_found = normalize_text(found_report.brand_model, remove_stopwords=False)
    # Avoid flagging minor typos like "samsng" vs "samsung" (WRatio >= 52 or ratio >= 48).
    if (
        len(b_lost) >= 2
        and len(b_found) >= 2
        and b_lost not in b_found
        and b_found not in b_lost
        and fuzz.ratio(b_lost, b_found) < 48.0
        and fuzz.WRatio(b_lost, b_found) < 52.0
    ):
        penalty += 5.0
        conflicts.append(
            f"Brand/model mismatch ('{lost_report.brand_model}' vs '{found_report.brand_model}')."
        )

    # 2. Clear color conflict (up to 3 points).
    lost_colors = _extract_color_groups(lost_report.color)
    found_colors = _extract_color_groups(found_report.color)
    if lost_colors and found_colors and lost_colors.isdisjoint(found_colors):
        penalty += 3.0
        conflicts.append(
            f"Opposing colors reported ('{lost_report.color}' vs '{found_report.color}')."
        )

    # 3. Clear distinctive-feature conflict (up to 3 points).
    f_lost = normalize_text(lost_report.distinctive_features, remove_stopwords=False)
    f_found = normalize_text(found_report.distinctive_features, remove_stopwords=False)
    if f_lost and f_found:
        lost_tokens = set(f_lost.split())
        found_tokens = set(f_found.split())
        neg_lost = _extract_negated_nouns(lost_report.distinctive_features)
        neg_found = _extract_negated_nouns(found_report.distinctive_features)

        feature_conflict = False
        if (neg_lost & (found_tokens - NEGATION_TOKENS)) or (
            neg_found & (lost_tokens - NEGATION_TOKENS)
        ):
            feature_conflict = True
        else:
            for left_term, right_term in OPPOSING_FEATURE_PAIRS:
                if (left_term in f_lost and right_term in f_found) or (
                    right_term in f_lost and left_term in f_found
                ):
                    feature_conflict = True
                    break

        if feature_conflict:
            penalty += 3.0
            conflicts.append("Distinctive features contain conflicting physical statements.")

    capped_penalty = round(min(10.0, penalty), 2)
    return {
        "penalty": capped_penalty,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
    }


def calculate_evidence_coverage(
    attribute_scores: dict[str, float | None],
    conflict_count: int = 0,
) -> dict[str, Any]:
    """
    Stage 7: Separate similarity from evidence coverage (% of configured weights available).
    Labels: 80-100 HIGH, 60-79.99 MEDIUM, <60 LOW EVIDENCE COVERAGE.
    """
    available_weight = 0
    attributes_compared = 0
    matching_attributes = 0

    for attr_name, weight in WEIGHTS.items():
        val = attribute_scores.get(attr_name)
        if val is not None:
            available_weight += weight
            attributes_compared += 1
            if val >= 60.0:
                matching_attributes += 1

    coverage = round((available_weight / TOTAL_CONFIGURED_WEIGHT) * 100.0, 2)
    if coverage >= 80.0:
        label = "HIGH EVIDENCE COVERAGE"
    elif coverage >= 60.0:
        label = "MEDIUM EVIDENCE COVERAGE"
    else:
        label = "LOW EVIDENCE COVERAGE"

    return {
        "coverage": coverage,
        "coverage_label": label,
        "available_weight": available_weight,
        "attributes_compared": attributes_compared,
        "matching_attributes": matching_attributes,
        "conflicting_attributes": conflict_count,
    }


def calculate_final_score(
    attribute_scores: dict[str, float | None],
    conflict_result: dict[str, Any],
    visual_result: dict[str, float] | None = None,
) -> dict[str, float]:
    """
    Stage 8: Compute weighted similarity_score over available attributes and subtract conflict penalty.
    """
    merged = dict(attribute_scores)
    if visual_result is not None:
        merged["photo"] = visual_result["visual_score"]
    else:
        merged.setdefault("photo", None)

    weighted_sum = 0.0
    available_weight = 0
    for attr_name, weight in WEIGHTS.items():
        val = merged.get(attr_name)
        if val is not None:
            weighted_sum += float(val) * weight
            available_weight += weight

    raw_similarity = (weighted_sum / available_weight) if available_weight > 0 else 0.0
    penalty = float(conflict_result.get("penalty", 0.0))
    adjusted_score = max(0.0, min(100.0, raw_similarity - penalty))

    return {
        "raw_similarity": round(raw_similarity, 2),
        "penalty": round(penalty, 2),
        "final_score": round(adjusted_score, 2),
    }


def _build_matching_reasons(
    lost_report: Report,
    attribute_scores: dict[str, float | None],
    visual_result: dict[str, float] | None,
    conflicts: list[str],
) -> list[str]:
    reasons: list[str] = []
    if lost_report.category == Report.Category.OTHER:
        reasons.append("Both reports describe compatible custom item categories.")
    else:
        reasons.append("Both reports describe the same item category.")

    if (attribute_scores.get("subcategory") or 0.0) >= 70.0:
        reasons.append("Item subcategories align closely.")
    if (attribute_scores.get("description") or 0.0) >= 70.0:
        reasons.append("The titles and descriptions contain highly similar terms.")
    elif (attribute_scores.get("description") or 0.0) >= 50.0:
        reasons.append("The descriptions share notable overlapping terms.")
    if (attribute_scores.get("brand_model") or 0.0) >= 75.0:
        reasons.append("Brand, manufacturer, or model details are highly similar.")
    if (attribute_scores.get("color") or 0.0) >= 80.0:
        reasons.append("The reported colors match.")
    if (attribute_scores.get("material") or 0.0) >= 80.0:
        reasons.append("The reported materials match.")
    if (attribute_scores.get("location") or 0.0) >= 70.0:
        reasons.append("The reported locations are similar.")
    if (attribute_scores.get("distinctive_features") or 0.0) >= 70.0:
        reasons.append("Distinctive physical features are similar.")
    if visual_result is not None and visual_result["visual_score"] >= 70.0:
        reasons.append("The photographs contain similar visual patterns.")
    for conflict in conflicts:
        reasons.append(f"Conflict noted: {conflict}")
    return reasons


def evaluate_report_pair(
    lost_report: Report,
    found_report: Report,
    thresholds: dict[str, float] | None = None,
    check_existing_match: bool = False,
) -> dict[str, Any] | None:
    """Run all deterministic matching stages for a (LOST, FOUND) pair."""
    eligible, _ = check_candidate_eligibility(
        lost_report, found_report, check_existing_match=check_existing_match
    )
    if not eligible:
        return None

    category_score = evaluate_category_compatibility(lost_report, found_report)
    if category_score is None:
        return None

    attr_result = calculate_attribute_similarity(
        lost_report, found_report, category_score=category_score
    )
    raw_attr_scores = attr_result["scores"]

    if not passes_evidence_gate(raw_attr_scores, attr_result["title_subcategory_score"]):
        return None

    visual_result = calculate_visual_similarity(lost_report, found_report)
    if visual_result is not None:
        raw_attr_scores["photo"] = visual_result["visual_score"]

    conflict_result = detect_conflicts(lost_report, found_report)
    score_result = calculate_final_score(raw_attr_scores, conflict_result, visual_result)

    final_score = score_result["final_score"]
    match_level = determine_match_level(final_score, thresholds=thresholds)
    if match_level is None:
        return None

    coverage_info = calculate_evidence_coverage(
        raw_attr_scores, conflict_count=conflict_result["conflict_count"]
    )

    clean_attribute_scores = {
        k: v for k, v in raw_attr_scores.items() if v is not None
    }
    if visual_result is not None:
        clean_attribute_scores["visual_breakdown"] = visual_result

    reasons = _build_matching_reasons(
        lost_report,
        clean_attribute_scores,
        visual_result,
        conflict_result["conflicts"],
    )

    photo_note = (
        "both reports included photographs."
        if visual_result is not None
        else "text-only comparison."
    )
    confidence_note = (
        f"{coverage_info['coverage_label']} ({coverage_info['coverage']}%): "
        f"Compared {coverage_info['attributes_compared']} attrs; {photo_note}"
    )

    return {
        "lost_report": lost_report,
        "found_report": found_report,
        "score": Decimal(f"{final_score:.2f}"),
        "match_level": match_level,
        "attribute_scores": clean_attribute_scores,
        "matching_reasons": reasons,
        "confidence_note": confidence_note[:100],
        "evidence_coverage": Decimal(f"{coverage_info['coverage']:.2f}"),
        "coverage_label": coverage_info["coverage_label"],
        "conflicts": conflict_result["conflicts"],
        "conflict_penalty": Decimal(f"{conflict_result['penalty']:.2f}"),
        "coverage_info": coverage_info,
    }


def rank_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Stage 9: Rank candidates by:
    1. Final similarity score, descending
    2. Evidence coverage, descending
    3. Candidate creation time, ascending
    """
    return sorted(
        candidates,
        key=lambda item: (
            -item["score"],
            -item["evidence_coverage"],
            item["tie_breaker"],
        ),
    )


def generate_matches_for_report(
    report: Report,
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
) -> list[Match]:
    """Execute full staged matching pipeline and persist up to 10 top ranked Matches."""
    candidates = retrieve_candidates(report, limit=candidate_limit)
    is_lost = report.report_type == Report.ReportType.LOST

    evaluated: list[dict[str, Any]] = []
    for candidate in candidates:
        lost_r = report if is_lost else candidate
        found_r = candidate if is_lost else report
        result = evaluate_report_pair(lost_r, found_r, check_existing_match=False)
        if result is not None:
            result["tie_breaker"] = candidate.created_at
            evaluated.append(result)

    ranked = rank_candidates(evaluated)
    rerank_response = rerank_candidates(report, ranked[:MAX_SUGGESTIONS_PER_REPORT])
    top_candidates = rerank_response["candidates"][:MAX_SUGGESTIONS_PER_REPORT]

    created_matches: list[Match] = []
    for item in top_candidates:
        try:
            match, created = Match.objects.get_or_create(
                lost_report=item["lost_report"],
                found_report=item["found_report"],
                defaults={
                    "score": item["score"],
                    "match_level": item["match_level"],
                    "attribute_scores": item["attribute_scores"],
                    "matching_reasons": item["matching_reasons"],
                    "confidence_note": item["confidence_note"],
                    "evidence_coverage": item["evidence_coverage"],
                    "coverage_label": item["coverage_label"],
                    "conflicts": item["conflicts"],
                    "conflict_penalty": item["conflict_penalty"],
                    "status": Match.Status.SUGGESTED,
                },
            )
        except IntegrityError:
            continue

        if created:
            created_matches.append(match)
            create_notification(
                recipient=match.lost_report.reporter,
                match=match,
                notification_type=Notification.NotificationType.MATCH_FOUND,
                title=f"Potential match found ({match.score}%)",
                message=(
                    f"A found report '{match.found_report.title}' matched your lost report "
                    f"'{match.lost_report.title}' with a {match.match_level} score of {match.score}%."
                ),
            )

    return created_matches
