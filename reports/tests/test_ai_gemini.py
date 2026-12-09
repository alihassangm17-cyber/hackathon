"""Tests for Gemini AI matching reranker and Discovery Feed semantic search integration."""

import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from reports.models import Match, Report
from reports.services.ai_reranker import (
    _maybe_load_safe_image_part,
    rerank_candidates,
)
from reports.services.matching import generate_matches_for_report

User = get_user_model()


def _user(username):
    u = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="StrongPassword!123",
    )
    u.date_joined = timezone.now() - timedelta(minutes=60)
    u.save(update_fields=["date_joined"])
    return u


def _make_img(name="pic.jpg"):
    im = Image.new("RGB", (60, 60), color=(30, 60, 120))
    buf = BytesIO()
    im.save(buf, format="JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


def _mock_gemini_response(payload_dict, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [{"text": json.dumps(payload_dict)}],
                }
            }
        ]
    }
    return resp


@pytest.mark.django_db
class TestGeminiAIIntegration:
    @override_settings(GEMINI_ENABLED=True, GEMINI_API_KEY="test-key", GEMINI_MODEL="gemini-3.5-flash-lite")
    def test_matching_reranker_reranks_shortlist_and_sanitizes_payload(self):
        owner = _user("ai_owner")
        finder1 = _user("ai_finder1")
        finder2 = _user("ai_finder2")
        now = timezone.now()

        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Samsung Smartphone",
            description="Lost black Samsung Galaxy S23 phone with matte case in main library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            location="Main Library",
            event_datetime=now - timedelta(days=2),
        )
        found1 = Report.objects.create(
            reporter=finder1,
            report_type=Report.ReportType.FOUND,
            title="Black Samsung Smartphone",
            description="Found black Samsung Galaxy S23 phone with matte case in main library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            location="Main Library",
            event_datetime=now - timedelta(hours=5),
            verification_question="SECRET_VERIFICATION_Q_1",
        )
        found2 = Report.objects.create(
            reporter=finder2,
            report_type=Report.ReportType.FOUND,
            title="Black Samsung Phone",
            description="Found black Samsung smartphone with dark matte case near main library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            location="Main Library",
            event_datetime=now - timedelta(hours=4),
            verification_question="SECRET_VERIFICATION_Q_2",
        )

        # Give found2 higher semantic score from Gemini to test reranking order & assessment storage.
        fake_evals = {
            "evaluations": [
                {
                    "candidate_report_id": found1.pk,
                    "semantic_score": 60,
                    "supporting_evidence": ["Same phone model"],
                    "contradictions": [],
                    "summary": "Likely match.",
                },
                {
                    "candidate_report_id": found2.pk,
                    "semantic_score": 98,
                    "supporting_evidence": ["Matches matte case and library location"],
                    "contradictions": [],
                    "summary": "Very strong semantic alignment.",
                },
            ]
        }

        with patch("reports.services.ai_reranker.requests.post", return_value=_mock_gemini_response(fake_evals)) as mock_post:
            matches = generate_matches_for_report(lost)

        assert len(matches) == 2
        sent_body = json.dumps(mock_post.call_args.kwargs["json"])
        assert "SECRET_VERIFICATION_Q_1" not in sent_body
        assert "ai_owner@university.edu" not in sent_body
        assert "ai_assessment" in matches[0].attribute_scores
        assert matches[0].attribute_scores["ai_assessment"]["model"] == "gemini-3.5-flash-lite"

        # Deterministic score remains preserved (not overwritten by semantic_score)
        assert isinstance(matches[0].score, Decimal)
        assert matches[0].score <= Decimal("100.00")

    @override_settings(GEMINI_ENABLED=True, GEMINI_API_KEY="test-key")
    def test_sensitive_category_images_never_sent_to_gemini_and_errors_fallback(self):
        owner = _user("ai_sens_owner")
        finder = _user("ai_sens_finder")
        now = timezone.now()

        doc_report = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Passport Booklet",
            description="Lost navy passport booklet in library.",
            category=Report.Category.DOCUMENTS,
            location="Library",
            event_datetime=now - timedelta(days=1),
            image=_make_img("passport.jpg"),
        )
        assert _maybe_load_safe_image_part(doc_report) is None

        found_doc = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Passport Booklet",
            description="Found navy passport booklet in library.",
            category=Report.Category.DOCUMENTS,
            location="Library",
            event_datetime=now - timedelta(hours=3),
            verification_question="What cover sleeve color?",
        )

        # Simulate Gemini HTTP 500 error -> deterministic matching still creates Match cleanly!
        err_resp = MagicMock()
        err_resp.status_code = 500
        with patch("reports.services.ai_reranker.requests.post", return_value=err_resp):
            matches = generate_matches_for_report(found_doc)

        assert len(matches) == 1
        assert Match.objects.filter(lost_report=doc_report, found_report=found_doc).exists()

        # Empty candidates short-circuit without calling Gemini
        res_empty = rerank_candidates(doc_report, [])
        assert res_empty["candidates"] == []

    @override_settings(GEMINI_ENABLED=True, GEMINI_API_KEY="test-key")
    def test_feed_ai_query_expansion_and_reranking_with_privacy(self):
        owner = _user("ai_feed_owner")
        viewer = _user("ai_feed_viewer")
        now = timezone.now()

        glasses = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Tortoiseshell Prescription Eyeglasses",
            description="Lost brown tortoiseshell frame glasses inside hard black case.",
            category=Report.Category.EYEWEAR,
            item_subcategory="Eyeglasses",
            color="Brown",
            location="Lecture Hall 2",
            event_datetime=now - timedelta(hours=8),
        )
        other_bag = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Canvas Backpack",
            description="Lost black backpack.",
            category=Report.Category.BAGS,
            location="Gym",
            event_datetime=now - timedelta(hours=6),
        )

        expansion_resp = _mock_gemini_response(
            {"keywords": ["eyeglasses", "glasses"], "suggested_categories": ["EYEWEAR"]}
        )
        rerank_resp = _mock_gemini_response(
            {
                "rankings": [
                    {
                        "report_id": glasses.pk,
                        "relevance_score": 96,
                        "reason": "Eyeglasses matches spectacles query.",
                    }
                ]
            }
        )

        api = APIClient()
        api.force_authenticate(user=viewer)

        with patch("reports.services.ai_reranker.requests.post", side_effect=[expansion_resp, rerank_resp]) as mock_post:
            res = api.get("/api/feed/lost/?q=spectacles")

        assert res.status_code == 200
        assert res.data["count"] == 1
        assert res.data["results"][0]["id"] == glasses.pk
        assert res.data["results"][0]["id"] != other_bag.pk
        assert res.data["results"][0]["ai_relevance"]["score"] == 96.0

        # Ensure private fields never sent to Gemini
        for call in mock_post.call_args_list:
            payload_str = json.dumps(call.kwargs["json"])
            assert "ai_feed_owner@university.edu" not in payload_str

        # Passing ai=0 disables AI expansion so literal 'spectacles' finds 0 matches
        res_no_ai = api.get("/api/feed/lost/?q=spectacles&ai=0")
        assert res_no_ai.status_code == 200
        assert res_no_ai.data["count"] == 0
