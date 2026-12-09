"""Unit and integration tests for Trackify 2.0 staged matching, pHash, conflicts, coverage, and AI hook."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image, ImageDraw

from reports.models import Match, Report
from reports.services.ai_reranker import rerank_candidates
from reports.services.images import calculate_phash, populate_report_image_metadata
from reports.services.matching import (
    calculate_attribute_similarity,
    calculate_evidence_coverage,
    calculate_final_score,
    calculate_text_similarity,
    calculate_visual_similarity,
    check_candidate_eligibility,
    detect_conflicts,
    evaluate_report_pair,
    generate_matches_for_report,
    normalize_text,
    passes_evidence_gate,
    rank_candidates,
    retrieve_candidates,
)

User = get_user_model()


def _user(username, minutes_ago=60):
    u = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="StrongPassword!123",
    )
    u.date_joined = timezone.now() - timedelta(minutes=minutes_ago)
    u.save(update_fields=["date_joined"])
    return u


def _make_photo(name="obj.jpg", variant=0):
    img = Image.new("RGB", (140, 140), color=(25, 35, 50))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20 + variant, 20, 110, 110], fill=(200, 170, 40))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return ContentFile(buf.getvalue(), name=name)


@pytest.mark.django_db
class TestTrackify2MatchingEngine:
    def test_roman_urdu_and_english_aliases_normalized(self):
        assert normalize_text("Kala batwa aur chabi") == "black wallet aur keys"
        assert normalize_text("Safed chashma aur ghari") == "white eyeglasses aur watch"

    def test_multi_signal_description_and_evidence_gate_without_long_description(self):
        owner = _user("v2_owner_gate")
        finder = _user("v2_finder_gate")

        # Short description, but brand_model >= 85 and distinctive_features >= 70
        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Scientific tool",
            description="Missing FX-991EX.",
            category=Report.Category.STATIONERY,
            item_subcategory="Calculator",
            brand_model="Casio FX-991EX",
            color="Black",
            distinctive_features="Initials AK scratched on cover",
            location="Exam Hall B",
            event_datetime=timezone.now() - timedelta(days=2),
        )
        found = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Classroom gadget",
            description="Picked up near podium.",
            category=Report.Category.STATIONERY,
            item_subcategory="Calculator",
            brand_model="Casio FX-991EX",
            color="Black",
            distinctive_features="Initials AK scratched on sliding cover",
            location="Exam Hall B",
            event_datetime=timezone.now() - timedelta(hours=5),
            verification_question="What initials are scratched on the cover?",
        )

        text_metrics = calculate_text_similarity(lost, found)
        assert text_metrics["description_score"] < 40.0

        attr_res = calculate_attribute_similarity(lost, found, category_score=100.0)
        assert passes_evidence_gate(attr_res["scores"], attr_res["title_subcategory_score"]) is True

        pair_result = evaluate_report_pair(lost, found)
        assert pair_result is not None
        assert pair_result["score"] >= Decimal("55.00")

    def test_image_only_cannot_pass_evidence_gate(self):
        owner = _user("v2_owner_imgonly")
        finder = _user("v2_finder_imgonly")

        lost = Report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Red Guitar Pick",
            description="Lost triangular red guitar pick.",
            category=Report.Category.MUSICAL_INSTRUMENTS,
            location="Music Room",
            event_datetime=timezone.now() - timedelta(days=1),
            image=_make_photo("same1.jpg"),
        )
        populate_report_image_metadata(lost)
        lost.save()

        found = Report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Blue Wooden Flute",
            description="Found blue bamboo flute in carry sleeve.",
            category=Report.Category.MUSICAL_INSTRUMENTS,
            location="Cafeteria",
            event_datetime=timezone.now() - timedelta(hours=2),
            image=_make_photo("same2.jpg"),
            verification_question="What color is the tassel?",
        )
        populate_report_image_metadata(found)
        found.save()

        assert evaluate_report_pair(lost, found) is None

    def test_conflict_detection_penalties_and_typo_tolerance(self):
        owner = _user("v2_owner_conflict")
        finder = _user("v2_finder_conflict")

        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Samsung Smartphone",
            description="Lost black smartphone with blue sticker in library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung",
            color="Black",
            distinctive_features="Blue sticker on back",
            location="Library",
            event_datetime=timezone.now() - timedelta(days=2),
        )
        found_conflict = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="White Apple Smartphone",
            description="Found smartphone in library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Apple",
            color="White",
            distinctive_features="No sticker on back",
            location="Library",
            event_datetime=timezone.now() - timedelta(hours=4),
            verification_question="What wallpaper is set?",
        )
        conflicts = detect_conflicts(lost, found_conflict)
        assert conflicts["conflict_count"] == 3
        assert conflicts["penalty"] == 10.0  # 5 + 3 + 3 capped at 10

        # Minor typo in brand ("Samsng" vs "Samsung") must NOT trigger brand conflict.
        found_typo = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Samsng Smartphone",
            description="Found black smartphone with blue sticker in library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsng",
            color="Black",
            distinctive_features="Blue sticker on back",
            location="Library",
            event_datetime=timezone.now() - timedelta(hours=4),
            verification_question="What wallpaper is set?",
        )
        typo_conflicts = detect_conflicts(lost, found_typo)
        assert typo_conflicts["conflict_count"] == 0
        assert typo_conflicts["penalty"] == 0.0

    def test_phash_visual_similarity_and_graceful_missing_image_fallback(self):
        owner = _user("v2_owner_phash")
        finder = _user("v2_finder_phash")

        lost = Report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Yellow Metal Badge",
            description="Lost yellow square badge in main hall.",
            category=Report.Category.ACCESSORIES,
            location="Main Hall",
            event_datetime=timezone.now() - timedelta(days=1),
            image=_make_photo("badge1.jpg", variant=0),
        )
        populate_report_image_metadata(lost)
        lost.save()
        assert len(lost.image_phash) == 16
        assert lost.image_phash == calculate_phash(_make_photo("badge_cmp.jpg", variant=0))

        found = Report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Yellow Metal Badge",
            description="Found yellow square badge in main hall.",
            category=Report.Category.ACCESSORIES,
            location="Main Hall",
            event_datetime=timezone.now() - timedelta(hours=2),
            image=_make_photo("badge2.jpg", variant=2),
            verification_question="What pin clasp is on the back?",
        )
        populate_report_image_metadata(found)
        found.save()

        vis = calculate_visual_similarity(lost, found)
        assert vis is not None
        assert vis["visual_score"] >= 80.0
        assert "phash_similarity" in vis
        assert "dhash_similarity" in vis
        assert "histogram_similarity" in vis

        # Corrupt / missing file on disk with empty hashes returns None gracefully without crashing.
        found_broken = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Yellow Metal Badge",
            description="Found yellow square badge in main hall.",
            category=Report.Category.ACCESSORIES,
            location="Main Hall",
            event_datetime=timezone.now() - timedelta(hours=2),
            image="report_images/does_not_exist.jpg",
            verification_question="What pin clasp is on the back?",
        )
        assert calculate_visual_similarity(lost, found_broken) is None

    def test_evidence_coverage_ranking_and_ai_reranker_disabled(self):
        coverage_high = calculate_evidence_coverage(
            {
                "category": 100.0,
                "subcategory": 100.0,
                "description": 90.0,
                "distinctive_features": 85.0,
                "brand_model": 90.0,
                "color": 100.0,
                "material": 100.0,
                "location": 90.0,
                "photo": None,
            }
        )
        assert coverage_high["coverage"] == 95.0
        assert coverage_high["coverage_label"] == "HIGH EVIDENCE COVERAGE"

        coverage_low = calculate_evidence_coverage(
            {
                "category": 100.0,
                "description": 80.0,
                "location": 70.0,
            }
        )
        assert coverage_low["coverage"] == 45.0
        assert coverage_low["coverage_label"] == "LOW EVIDENCE COVERAGE"

        now = timezone.now()
        c_low_cov = {
            "score": Decimal("90.00"),
            "evidence_coverage": Decimal("50.00"),
            "tie_breaker": now - timedelta(hours=2),
        }
        c_high_cov = {
            "score": Decimal("90.00"),
            "evidence_coverage": Decimal("85.00"),
            "tie_breaker": now - timedelta(hours=1),
        }
        ranked = rank_candidates([c_low_cov, c_high_cov])
        assert ranked[0] is c_high_cov

        owner = _user("v2_ai_owner")
        finder = _user("v2_ai_finder")
        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Watch",
            description="Lost black Casio watch in gym.",
            category=Report.Category.WATCHES,
            location="Gym",
            event_datetime=now - timedelta(days=1),
        )
        found = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Watch",
            description="Found black Casio watch in gym.",
            category=Report.Category.WATCHES,
            location="Gym",
            event_datetime=now - timedelta(hours=2),
            verification_question="What strap material?",
        )

        ok, _ = check_candidate_eligibility(lost, found)
        assert ok is True
        assert retrieve_candidates(lost).count() == 1

        rerank_out = rerank_candidates(lost, ranked)
        assert rerank_out["ai_enabled"] is False
        assert rerank_out["candidates"] == ranked

        score_res = calculate_final_score(
            {"category": 100.0, "description": 80.0, "location": 80.0},
            {"penalty": 0.0},
        )
        assert score_res["final_score"] > 55.0

        matches = generate_matches_for_report(found)
        assert len(matches) == 1
        assert matches[0].coverage_label == "LOW EVIDENCE COVERAGE"
        assert Match.objects.filter(pk=matches[0].pk).exists()
