"""Tests for universal item categories, subcategories, custom categories, and privacy protections."""

from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from PIL import Image, ImageDraw
from rest_framework.test import APIClient

from reports.categories import (
    CATEGORY_SUBCATEGORY_SUGGESTIONS,
    EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY,
)
from reports.models import FraudLevel, Match, Report
from reports.services.fraud import evaluate_report_fraud
from reports.services.matching import evaluate_report_pair, generate_matches_for_report
from reports.services.workflow import claim_match, submit_report

User = get_user_model()


def _make_user(username, minutes_ago=60):
    user = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="StrongPassword!123",
    )
    user.date_joined = timezone.now() - timedelta(minutes=minutes_ago)
    user.save(update_fields=["date_joined"])
    return user


def _make_photo(name="item.jpg", color=(40, 80, 140)):
    img = Image.new("RGB", (120, 120), color=color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 100, 100], fill=(220, 190, 50))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@pytest.mark.django_db
class TestUniversalCategoriesAndPrivacy:
    def test_all_22_canonical_categories_defined_and_suggestions_exist(self):
        expected = {
            "ELECTRONICS",
            "BAGS",
            "WALLETS",
            "DOCUMENTS",
            "PAYMENT_CARDS",
            "CASH",
            "JEWELRY",
            "WATCHES",
            "CLOTHING",
            "FOOTWEAR",
            "KEYS",
            "BOOKS",
            "STATIONERY",
            "EYEWEAR",
            "ACCESSORIES",
            "SPORTS_EQUIPMENT",
            "MUSICAL_INSTRUMENTS",
            "TOOLS",
            "HOUSEHOLD_ITEMS",
            "TOYS",
            "MEDICAL_AIDS",
            "OTHER",
        }
        assert {c for c, _ in Report.Category.choices} == expected
        for cat in expected:
            assert cat in CATEGORY_SUBCATEGORY_SUGGESTIONS

    def test_wallet_purse_and_eyewear_aliases_and_material_matching(self):
        owner = _make_user("u_wallet_owner")
        finder = _make_user("u_wallet_finder")

        lost_wallet = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Brown Bi-Fold Purse",
            description="Lost a brown purse near the cafeteria tables.",
            category=Report.Category.WALLETS,
            item_subcategory="Purse",
            brand_model="Fossil",
            color="Brown",
            material="Leather",
            location="Cafeteria",
            event_datetime=timezone.now() - timedelta(days=2),
        )
        found_wallet = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Brown Leather Wallet",
            description="Found a brown wallet near the cafeteria tables.",
            category=Report.Category.WALLETS,
            item_subcategory="Wallet",
            brand_model="Fossil",
            color="Brown",
            material="Leather",
            location="Cafeteria",
            event_datetime=timezone.now() - timedelta(hours=6),
            verification_question="What non-sensitive receipt is inside?",
        )
        matches = generate_matches_for_report(found_wallet)
        assert len(matches) == 1
        assert matches[0].lost_report == lost_wallet
        assert matches[0].match_level == Match.MatchLevel.STRONG

        # Eyewear alias: spectacles <-> eyeglasses
        lost_glasses = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Frame Spectacles",
            description="Lost black spectacles in hard case in lecture hall.",
            category=Report.Category.EYEWEAR,
            item_subcategory="Spectacles",
            color="Black",
            location="Lecture Hall 1",
            event_datetime=timezone.now() - timedelta(days=1),
        )
        found_glasses = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Frame Eyeglasses",
            description="Found black eyeglasses inside hard case in lecture hall.",
            category=Report.Category.EYEWEAR,
            item_subcategory="Eyeglasses",
            color="Black",
            location="Lecture Hall 1",
            event_datetime=timezone.now() - timedelta(hours=3),
            verification_question="What color is the cleaning cloth inside the case?",
        )
        eyewear_matches = generate_matches_for_report(found_glasses)
        assert len(eyewear_matches) == 1
        assert eyewear_matches[0].lost_report == lost_glasses

    def test_other_category_requires_custom_category_and_blocks_unrelated_other(self):
        owner = _make_user("u_other_owner")
        finder = _make_user("u_other_finder")

        # Model validation requires custom_category for OTHER.
        invalid_other = Report(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Tripod",
            description="Lost aluminum tripod stand.",
            category=Report.Category.OTHER,
            custom_category="",
            location="Campus Lawn",
            event_datetime=timezone.now() - timedelta(hours=5),
        )
        with pytest.raises(ValidationError) as exc_info:
            invalid_other.full_clean()
        assert "custom_category" in exc_info.value.message_dict

        # API validation also requires custom_category for OTHER.
        api_client = APIClient()
        api_client.force_authenticate(user=owner)
        res = api_client.post(
            "/api/reports/",
            {
                "report_type": "LOST",
                "title": "Tripod",
                "description": "Lost aluminum tripod stand.",
                "category": "OTHER",
                "location": "Campus Lawn",
                "event_datetime": (timezone.now() - timedelta(hours=5)).isoformat(),
            },
            format="json",
        )
        assert res.status_code == 400
        assert "custom_category" in res.data

        # Compatible OTHER reports match, unrelated OTHER reports do NOT match.
        lost_tripod = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Aluminum Camera Tripod",
            description="Lost black aluminum camera tripod stand with carrying bag.",
            category=Report.Category.OTHER,
            custom_category="Camera Tripod",
            item_subcategory="Folding Tripod",
            color="Black",
            location="Media Lab",
            event_datetime=timezone.now() - timedelta(days=1),
        )
        found_tripod = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Aluminum Camera Tripod Stand",
            description="Found black aluminum camera tripod stand with zip bag.",
            category=Report.Category.OTHER,
            custom_category="Camera Tripod Stand",
            item_subcategory="Tripod",
            color="Black",
            location="Media Lab",
            event_datetime=timezone.now() - timedelta(hours=4),
            verification_question="What brand label is on the leg clamp?",
        )
        unrelated_pump = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Aluminum Bicycle Pump",
            description="Found black aluminum portable bicycle pump with zip bag.",
            category=Report.Category.OTHER,
            custom_category="Bicycle Equipment",
            item_subcategory="Air Pump",
            color="Black",
            location="Media Lab",
            event_datetime=timezone.now() - timedelta(hours=4),
            verification_question="What nozzle adapter is attached?",
        )

        assert evaluate_report_pair(lost_tripod, unrelated_pump) is None
        matches = generate_matches_for_report(lost_tripod)
        assert len(matches) == 1
        assert matches[0].found_report == found_tripod

    def test_sensitive_categories_disable_external_ai_and_protect_media(self):
        assert EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY[Report.Category.DOCUMENTS] is False
        assert EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY[Report.Category.PAYMENT_CARDS] is False
        assert EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY[Report.Category.BAGS] is True

        owner = _make_user("u_sens_owner")
        finder = _make_user("u_sens_finder")
        outsider = _make_user("u_sens_outsider")

        lost_card = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Blue Bank Debit Card",
            description="Lost blue bank debit card inside transparent card sleeve at library.",
            category=Report.Category.PAYMENT_CARDS,
            item_subcategory="Debit Card",
            brand_model="University Bank",
            color="Blue",
            location="Main Library",
            event_datetime=timezone.now() - timedelta(days=1),
        )
        found_card = Report(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Blue Debit Card in Sleeve",
            description="Found blue bank debit card inside transparent card sleeve at library.",
            category=Report.Category.PAYMENT_CARDS,
            item_subcategory="Debit Card",
            brand_model="University Bank",
            color="Blue",
            location="Main Library",
            event_datetime=timezone.now() - timedelta(hours=2),
            image=_make_photo("redacted_card.jpg"),
            verification_question="What sticker is on the clear plastic sleeve?",
        )
        saved_found, matches, _ = submit_report(found_card)
        assert len(matches) == 1
        assert saved_found.is_sensitive_category is True

        image_url = saved_found.image.url
        anon_client = Client(HTTP_HOST="localhost")
        assert anon_client.get(image_url).status_code == 403

        outsider_client = Client(HTTP_HOST="localhost")
        outsider_client.force_login(outsider)
        assert outsider_client.get(image_url).status_code == 403

        # Reporter (finder) and matched LOST owner can access the protected photo.
        finder_client = Client(HTTP_HOST="localhost")
        finder_client.force_login(finder)
        assert finder_client.get(image_url).status_code == 200

        owner_client = Client(HTTP_HOST="localhost")
        owner_client.force_login(owner)
        assert owner_client.get(image_url).status_code == 200

        # Conversely, LOST photo is hidden from finder until claimed.
        lost_card.image = _make_photo("lost_doc.jpg", color=(100, 50, 50))
        lost_card.save(update_fields=["image"])
        assert finder_client.get(lost_card.image.url).status_code == 403
        claim_match(matches[0], owner, "Small star sticker on sleeve")
        assert finder_client.get(lost_card.image.url).status_code == 200

    def test_fraud_checks_are_category_agnostic_and_do_not_penalize_high_value_items(self):
        user = _make_user("u_jewelry_cash")
        jewelry_report = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="Gold-Toned Band Ring",
            description="Lost a yellow gold-toned band ring with small engraved pattern.",
            category=Report.Category.JEWELRY,
            item_subcategory="Ring",
            color="Gold",
            material="Metal",
            location="Gym Locker Room",
            event_datetime=timezone.now() - timedelta(hours=3),
        )
        cash_report = Report(
            reporter=user,
            report_type=Report.ReportType.LOST,
            title="White Envelope with Banknotes",
            description="Lost a white paper envelope containing currency notes near registrar.",
            category=Report.Category.CASH,
            item_subcategory="Cash Envelope",
            color="White",
            location="Registrar Office",
            event_datetime=timezone.now() - timedelta(hours=2),
        )
        j_score, j_level, _ = evaluate_report_fraud(jewelry_report)
        c_score, c_level, _ = evaluate_report_fraud(cash_report)
        assert j_score == 0 and j_level == FraudLevel.LOW
        assert c_score == 0 and c_level == FraudLevel.LOW
