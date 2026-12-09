"""Unit and integration tests for Trackify's deterministic matching engine."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image, ImageDraw

from reports.models import FraudLevel, Match, Report
from reports.services.matching import (
    _compute_description_score,
    determine_match_level,
    evaluate_report_pair,
    generate_matches_for_report,
    normalize_text,
)

User = get_user_model()


def make_image_file(name="phone.jpg", bg=(20, 20, 30), accent=(40, 120, 240)):
    img = Image.new("RGB", (120, 160), color=bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 100, 140], fill=accent)
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return ContentFile(buf.getvalue(), name=name)


def make_user(username, minutes_ago=60):
    user = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="TestPassword!123",
    )
    user.date_joined = timezone.now() - timedelta(minutes=minutes_ago)
    user.save(update_fields=["date_joined"])
    return user


def make_report(
    reporter,
    report_type=Report.ReportType.LOST,
    title="Black Samsung Smartphone",
    description="Lost black Samsung Galaxy S23 phone with matte case in university library.",
    category=Report.Category.ELECTRONICS,
    brand_model="Samsung Galaxy S23",
    color="Black",
    distinctive_features="Small blue sticker on back",
    location="University Main Library",
    hours_ago=24,
    verification_question="",
    fraud_level=FraudLevel.LOW,
    fraud_reviewed=False,
    image_hash="",
    image_hist=None,
    status=Report.Status.OPEN,
):
    if report_type == Report.ReportType.FOUND and not verification_question:
        verification_question = "What sticker is on the back?"
    return Report.objects.create(
        reporter=reporter,
        report_type=report_type,
        title=title,
        description=description,
        category=category,
        brand_model=brand_model,
        color=color,
        distinctive_features=distinctive_features,
        location=location,
        event_datetime=timezone.now() - timedelta(hours=hours_ago),
        verification_question=verification_question,
        fraud_level=fraud_level,
        fraud_reviewed=fraud_reviewed,
        image_hash=image_hash,
        image_hist=image_hist,
        status=status,
    )


@pytest.mark.django_db
class TestMatchingEngine:
    def test_opposite_types_can_match(self):
        ali = make_user("ali")
        sara = make_user("sara")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            description="Found black Samsung Galaxy S23 phone with matte case in library.",
            hours_ago=12,
        )
        matches = generate_matches_for_report(found)
        assert len(matches) == 1
        assert matches[0].lost_report == lost
        assert matches[0].found_report == found
        assert matches[0].score >= Decimal("55.00")

    def test_same_types_cannot_match(self):
        u1 = make_user("u1")
        u2 = make_user("u2")
        make_report(u1, Report.ReportType.LOST, hours_ago=48)
        lost2 = make_report(u2, Report.ReportType.LOST, hours_ago=12)
        assert generate_matches_for_report(lost2) == []

    def test_same_users_reports_cannot_match(self):
        u1 = make_user("same_user")
        make_report(u1, Report.ReportType.LOST, hours_ago=48)
        found = make_report(u1, Report.ReportType.FOUND, hours_ago=12)
        assert generate_matches_for_report(found) == []

    def test_different_categories_cannot_match(self):
        ali = make_user("ali_cat")
        sara = make_user("sara_cat")
        make_report(ali, Report.ReportType.LOST, category=Report.Category.ELECTRONICS, hours_ago=48)
        found = make_report(sara, Report.ReportType.FOUND, category=Report.Category.BAGS, hours_ago=12)
        assert generate_matches_for_report(found) == []

    def test_found_event_before_lost_event_cannot_match(self):
        ali = make_user("ali_time")
        sara = make_user("sara_time")
        make_report(ali, Report.ReportType.LOST, hours_ago=10)
        found = make_report(sara, Report.ReportType.FOUND, hours_ago=40)
        assert generate_matches_for_report(found) == []

    def test_found_event_after_lost_event_can_match(self):
        ali = make_user("ali_ok_time")
        sara = make_user("sara_ok_time")
        make_report(ali, Report.ReportType.LOST, hours_ago=72)
        found = make_report(sara, Report.ReportType.FOUND, hours_ago=24)
        matches = generate_matches_for_report(found)
        assert len(matches) == 1

    def test_optional_missing_attributes_excluded_from_denominator(self):
        ali = make_user("ali_opt")
        sara = make_user("sara_opt")
        lost = make_report(
            ali,
            Report.ReportType.LOST,
            brand_model="",
            color="",
            distinctive_features="",
            hours_ago=48,
        )
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            description="Lost black Samsung Galaxy S23 phone with matte case in university library.",
            brand_model="Samsung",
            color="Black",
            distinctive_features="Sticker",
            hours_ago=12,
        )
        result = evaluate_report_pair(lost, found)
        assert result is not None
        assert "brand_model" not in result["attribute_scores"]
        assert "color" not in result["attribute_scores"]
        assert "distinctive_features" not in result["attribute_scores"]
        # Only category (100), description (100), location (100) compared -> score 100.00!
        assert result["score"] == Decimal("100.00")

    def test_short_descriptions_receive_penalty(self):
        ali = make_user("ali_short")
        sara = make_user("sara_short")
        lost = make_report(
            ali,
            Report.ReportType.LOST,
            title="Phone",
            description="Black Samsung",
            hours_ago=48,
        )
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            title="Phone",
            description="Black Samsung",
            hours_ago=12,
        )
        # "phone black samsung" has 3 tokens (< 4), so 100 * 0.8 = 80.0
        desc_score = _compute_description_score(lost, found)
        assert desc_score == 80.0

    def test_description_similarity_below_40_is_rejected(self):
        ali = make_user("ali_low_desc")
        sara = make_user("sara_low_desc")
        lost = make_report(
            ali,
            Report.ReportType.LOST,
            title="Gaming Laptop Charger",
            description="Lenovo 230W brick power adapter with braided cable.",
            brand_model="Lenovo",
            color="Black",
            distinctive_features="Braided power cord",
            hours_ago=48,
        )
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            title="Wireless Bluetooth Speaker",
            description="JBL cylindrical portable speaker waterproof edition.",
            brand_model="JBL",
            color="Red",
            distinctive_features="Waterproof fabric mesh",
            hours_ago=12,
        )
        assert evaluate_report_pair(lost, found) is None

    def test_results_below_55_do_not_create_match(self):
        ali = make_user("ali_54")
        sara = make_user("sara_54")
        make_report(
            ali,
            Report.ReportType.LOST,
            title="Samsung Electronics Device",
            description="Samsung electronic portable audio receiver black matte finish carrying case.",
            brand_model="Sony Alpha",
            color="Yellow",
            distinctive_features="Cracked hinge",
            location="North Parking Lot",
            hours_ago=48,
        )
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            title="Samsung Electronics Charger",
            description="Samsung electronic desktop power supply white plastic housing cord.",
            brand_model="Apple Watch",
            color="Purple",
            distinctive_features="Engraved butterfly",
            location="South Stadium Gate",
            hours_ago=12,
        )
        assert generate_matches_for_report(found) == []

    def test_threshold_levels(self):
        assert determine_match_level(54.99) is None
        assert determine_match_level(55.00) == Match.MatchLevel.REVIEW
        assert determine_match_level(64.99) == Match.MatchLevel.REVIEW
        assert determine_match_level(65.00) == Match.MatchLevel.POSSIBLE
        assert determine_match_level(79.99) == Match.MatchLevel.POSSIBLE
        assert determine_match_level(80.00) == Match.MatchLevel.STRONG
        assert determine_match_level(100.00) == Match.MatchLevel.STRONG

    def test_results_sorted_descending(self):
        ali = make_user("ali_sort")
        sara1 = make_user("sara_sort_1")
        sara2 = make_user("sara_sort_2")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        make_report(
            sara1,
            Report.ReportType.FOUND,
            title="Samsung Phone",
            description="Found Samsung phone with case near campus building.",
            brand_model="Samsung A14",
            color="Gray",
            distinctive_features="",
            location="Cafeteria",
            hours_ago=12,
        )
        make_report(
            sara2,
            Report.ReportType.FOUND,
            title="Black Samsung Galaxy S23 Smartphone",
            description="Found black Samsung Galaxy S23 phone with matte case in university library.",
            brand_model="Samsung Galaxy S23",
            color="Black",
            distinctive_features="Small blue sticker on back",
            location="University Main Library",
            hours_ago=12,
        )
        matches = generate_matches_for_report(lost)
        assert len(matches) == 2
        assert matches[0].score >= matches[1].score

    def test_duplicate_processing_creates_no_duplicate_match(self):
        ali = make_user("ali_dup")
        sara = make_user("sara_dup")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        make_report(sara, Report.ReportType.FOUND, hours_ago=12)
        first = generate_matches_for_report(lost)
        second = generate_matches_for_report(lost)
        assert len(first) == 1
        assert second == []
        assert Match.objects.filter(lost_report=lost).count() == 1

    def test_high_fraud_reports_excluded_until_reviewed(self):
        ali = make_user("ali_fraud")
        sara = make_user("sara_fraud")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        found = make_report(
            sara,
            Report.ReportType.FOUND,
            hours_ago=12,
            fraud_level=FraudLevel.HIGH,
            fraud_reviewed=False,
        )
        assert generate_matches_for_report(lost) == []
        found.fraud_reviewed = True
        found.save(update_fields=["fraud_reviewed"])
        assert len(generate_matches_for_report(found)) == 1

    def test_photo_similarity_used_only_when_both_images_exist(self):
        ali = make_user("ali_img")
        sara = make_user("sara_img")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        found = make_report(sara, Report.ReportType.FOUND, hours_ago=12)
        res_text_only = evaluate_report_pair(lost, found)
        assert "photo" not in res_text_only["attribute_scores"]

        lost.image_hash = "0000ffff0000ffff"
        lost.image_hist = [0.5, 0.5] + [0.0] * 6 + [0.5, 0.5] + [0.0] * 6 + [0.5, 0.5] + [0.0] * 6
        found.image_hash = "0000ffff0000ffff"
        found.image_hist = lost.image_hist
        res_with_photos = evaluate_report_pair(lost, found)
        assert "photo" in res_with_photos["attribute_scores"]
        assert res_with_photos["attribute_scores"]["photo"] == 100.0

    def test_matching_reasons_and_synonyms_are_dynamic(self):
        assert normalize_text("Found grey smartphone in CS Dept Lib without case") == (
            "gray phone computer science department library without case"
        )
        ali = make_user("ali_reason")
        sara = make_user("sara_reason")
        lost = make_report(ali, Report.ReportType.LOST, hours_ago=48)
        found = make_report(sara, Report.ReportType.FOUND, hours_ago=12)
        res = evaluate_report_pair(lost, found)
        assert res is not None
        assert len(res["matching_reasons"]) >= 4
        assert "Compared" in res["confidence_note"]
