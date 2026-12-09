"""Tests for the Lost Items Discovery Feed, Feed API, privacy protections, and 'I found this item'."""

from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from reports.models import FraudLevel, Match, Notification, Report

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


def _img(name="feed.jpg", color=(30, 90, 150)):
    im = Image.new("RGB", (80, 80), color=color)
    buf = BytesIO()
    im.save(buf, format="JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@pytest.mark.django_db
class TestLostItemsDiscoveryFeed:
    def test_feed_eligibility_rules_and_auth_required(self):
        owner = _user("feed_owner")
        finder = _user("feed_finder")
        now = timezone.now()

        # Eligible OPEN LOST report
        open_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Visible Open Lost Backpack",
            description="Lost navy backpack near library.",
            category=Report.Category.BAGS,
            location="Library",
            event_datetime=now - timedelta(days=1),
            status=Report.Status.OPEN,
            is_feed_visible=True,
        )
        # Excluded: FOUND report
        found_rep = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Found Backpack",
            description="Found backpack.",
            category=Report.Category.BAGS,
            location="Library",
            event_datetime=now - timedelta(hours=5),
            verification_question="Color inside?",
        )
        # Excluded: CLAIM_PENDING LOST report
        claim_pending_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Claim Pending Ring",
            description="Lost silver ring.",
            category=Report.Category.JEWELRY,
            location="Gym",
            event_datetime=now - timedelta(days=2),
            status=Report.Status.CLAIM_PENDING,
        )
        # Excluded: RESOLVED LOST report
        resolved_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Resolved Keys",
            description="Lost brass keys.",
            category=Report.Category.KEYS,
            location="Gate",
            event_datetime=now - timedelta(days=2),
            status=Report.Status.RESOLVED,
        )
        # Excluded: Hidden by owner
        hidden_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Hidden Lost Watch",
            description="Private watch report.",
            category=Report.Category.WATCHES,
            location="Dorm",
            event_datetime=now - timedelta(days=1),
            is_feed_visible=False,
        )
        # Excluded: Uncleared HIGH fraud LOST report
        high_fraud_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Flagged Fraud Report",
            description="Suspicious report.",
            category=Report.Category.OTHER,
            custom_category="Misc",
            location="Campus",
            event_datetime=now - timedelta(days=1),
            fraud_level=FraudLevel.HIGH,
            fraud_reviewed=False,
        )

        # Unauthenticated blocked
        assert Client(HTTP_HOST="localhost").get("/feed/").status_code == 302
        assert APIClient().get("/api/feed/lost/").status_code == 401

        api = APIClient()
        api.force_authenticate(user=finder)
        res = api.get("/api/feed/lost/")
        assert res.status_code == 200
        returned_ids = {item["id"] for item in res.data["results"]}
        assert open_lost.pk in returned_ids
        assert found_rep.pk not in returned_ids
        assert claim_pending_lost.pk not in returned_ids
        assert resolved_lost.pk not in returned_ids
        assert hidden_lost.pk not in returned_ids
        assert high_fraud_lost.pk not in returned_ids

        # Detail page also returns 404 for ineligible reports
        web = Client(HTTP_HOST="localhost")
        web.force_login(finder)
        assert web.get(f"/feed/{open_lost.pk}/").status_code == 200
        assert web.get(f"/feed/{found_rep.pk}/").status_code == 404
        assert web.get(f"/feed/{hidden_lost.pk}/").status_code == 404
        assert web.get(f"/feed/{claim_pending_lost.pk}/").status_code == 404

    def test_feed_search_filters_sorting_and_pagination(self):
        owner = _user("feed_filter_owner")
        viewer = _user("feed_filter_viewer")
        now = timezone.now()

        for idx in range(14):
            Report.objects.create(
                reporter=owner,
                report_type=Report.ReportType.LOST,
                title=f"Lost Item #{idx}",
                description=f"Lost item description {idx}",
                category=Report.Category.BOOKS if idx < 13 else Report.Category.BAGS,
                item_subcategory="Textbook" if idx < 13 else "Backpack",
                brand_model="Pearson" if idx < 13 else "Nike",
                color="Blue" if idx < 13 else "Red",
                location="Main Library" if idx < 13 else "Sports Gym",
                event_datetime=now - timedelta(days=1 if idx == 13 else 5),
            )

        api = APIClient()
        api.force_authenticate(user=viewer)

        # Pagination: 12 items on page 1, 2 items on page 2
        p1 = api.get("/api/feed/lost/")
        assert p1.status_code == 200
        assert p1.data["count"] == 14
        assert len(p1.data["results"]) == 12
        p2 = api.get("/api/feed/lost/?page=2")
        assert len(p2.data["results"]) == 2

        # Search + filters + date range
        filtered = api.get(
            "/api/feed/lost/",
            {
                "q": "Backpack",
                "category": "BAGS",
                "subcategory": "Backpack",
                "brand_model": "Nike",
                "color": "Red",
                "location": "Gym",
                "date_from": (now - timedelta(days=2)).date().isoformat(),
                "date_to": now.date().isoformat(),
            },
        )
        assert filtered.status_code == 200
        assert filtered.data["count"] == 1
        assert filtered.data["results"][0]["title"] == "Lost Item #13"

        # Sorting oldest first vs newest first
        oldest = api.get("/api/feed/lost/?ordering=created_at")
        newest = api.get("/api/feed/lost/?ordering=-created_at")
        assert oldest.data["results"][0]["title"] == "Lost Item #0"
        assert newest.data["results"][0]["title"] == "Lost Item #13"

    def test_feed_privacy_and_sensitive_image_protection(self):
        owner = _user("feed_priv_owner")
        viewer = _user("feed_priv_viewer")
        now = timezone.now()

        # Sensitive category (DOCUMENTS) with show_image_in_feed=True MUST still hide photo!
        doc_lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Student ID Card",
            description="Lost laminated student ID card.",
            category=Report.Category.DOCUMENTS,
            item_subcategory="Student ID",
            location="Main Hall",
            event_datetime=now - timedelta(hours=6),
            image=_img("doc.jpg"),
            show_image_in_feed=True,
        )
        # Non-sensitive with show_image_in_feed=False MUST hide photo
        bag_hidden_img = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Backpack Hidden Photo",
            description="Lost black backpack.",
            category=Report.Category.BAGS,
            location="Main Hall",
            event_datetime=now - timedelta(hours=5),
            image=_img("bag1.jpg"),
            show_image_in_feed=False,
        )
        # Non-sensitive with show_image_in_feed=True MAY display photo
        bag_public_img = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Green Backpack Public Photo",
            description="Lost green backpack.",
            category=Report.Category.BAGS,
            location="Main Hall",
            event_datetime=now - timedelta(hours=4),
            image=_img("bag2.jpg"),
            show_image_in_feed=True,
        )

        api = APIClient()
        api.force_authenticate(user=viewer)
        res = api.get("/api/feed/lost/")
        by_id = {item["id"]: item for item in res.data["results"]}

        # No private fields exposed
        sample = by_id[doc_lost.pk]
        for forbidden in ("reporter", "email", "verification_question", "fraud_score", "fraud_reasons"):
            assert forbidden not in sample

        assert by_id[doc_lost.pk]["feed_image_url"] is None
        assert by_id[bag_hidden_img.pk]["feed_image_url"] is None
        assert by_id[bag_public_img.pk]["feed_image_url"] is not None

        # Media endpoint also enforces the exact same rule
        web = Client(HTTP_HOST="localhost")
        web.force_login(viewer)
        assert web.get(doc_lost.image.url).status_code == 403
        assert web.get(bag_hidden_img.image.url).status_code == 403
        assert web.get(bag_public_img.image.url).status_code == 200

    def test_own_report_hides_i_found_button_and_found_for_flow_runs_real_matching(self):
        owner = _user("flow_owner")
        finder = _user("flow_finder")
        now = timezone.now()

        lost = Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Silver Fossil Wristwatch",
            description="Lost silver Fossil analog wristwatch with leather strap near Student Union.",
            category=Report.Category.WATCHES,
            item_subcategory="Wristwatch",
            brand_model="Fossil",
            color="Silver",
            material="Stainless Steel",
            distinctive_features="Engraved backplate",
            location="Student Union",
            event_datetime=now - timedelta(days=1),
        )

        # Owner sees "Your Report" and NO "I found this item" button
        owner_web = Client(HTTP_HOST="localhost")
        owner_web.force_login(owner)
        res_owner_feed = owner_web.get("/feed/")
        assert res_owner_feed.status_code == 200
        assert b"Your Report" in res_owner_feed.content
        assert f"found_for={lost.pk}".encode() not in res_owner_feed.content

        # Finder sees "I found this item" link and prefilled FOUND form without copied description
        finder_web = Client(HTTP_HOST="localhost")
        finder_web.force_login(finder)
        res_finder_feed = finder_web.get("/feed/")
        assert f"found_for={lost.pk}".encode() in res_finder_feed.content

        prefill = finder_web.get(f"/reports/new/?found_for={lost.pk}")
        assert prefill.status_code == 200
        form = prefill.context["form"]
        assert form.initial["report_type"] == Report.ReportType.FOUND
        assert form.initial["category"] == Report.Category.WATCHES
        assert form.initial["item_subcategory"] == "Wristwatch"
        assert form.initial["title"] == "Silver Fossil Wristwatch"
        assert "description" not in form.initial

        # Finder submits independent FOUND report -> real matching creates SUGGESTED Match & notifies owner!
        found_dt = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        post_res = finder_web.post(
            f"/reports/new/?found_for={lost.pk}",
            {
                "report_type": Report.ReportType.FOUND,
                "category": Report.Category.WATCHES,
                "item_subcategory": "Wristwatch",
                "title": "Silver Fossil Watch",
                "description": "Found a silver Fossil wristwatch near the Student Union lounge.",
                "brand_model": "Fossil",
                "color": "Silver",
                "material": "Stainless Steel",
                "distinctive_features": "Engraved backplate",
                "location": "Student Union",
                "event_datetime": found_dt,
                "verification_question": "What initials are engraved on the backplate?",
            },
        )
        assert post_res.status_code == 200
        assert Match.objects.filter(lost_report=lost).count() == 1
        assert Notification.objects.filter(
            recipient=owner,
            notification_type=Notification.NotificationType.MATCH_FOUND,
        ).exists()
