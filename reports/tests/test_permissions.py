"""Permission, authentication, API security, and template view tests."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from reports.models import Notification, Report
from reports.services.matching import generate_matches_for_report
from reports.services.workflow import claim_match

User = get_user_model()


@pytest.mark.django_db
class TestPermissionsAndAuth:
    def test_unauthenticated_api_access_rejected(self):
        client = APIClient()
        assert client.get("/api/reports/").status_code == 401
        assert client.post("/api/reports/", {}, format="json").status_code == 401
        assert client.get("/api/matches/").status_code == 401
        assert client.get("/api/notifications/").status_code == 401

    def test_unique_email_and_no_password_in_auth_response(self):
        client = APIClient()
        res1 = client.post(
            "/api/auth/register/",
            {
                "username": "user_one",
                "email": "Student@University.EDU",
                "password": "StrongPassword!123",
            },
            format="json",
        )
        assert res1.status_code == 201
        assert "password" not in res1.data["user"]

        res2 = client.post(
            "/api/auth/register/",
            {
                "username": "user_two",
                "email": "student@university.edu",
                "password": "StrongPassword!123",
            },
            format="json",
        )
        assert res2.status_code == 400
        assert "email" in res2.data

    def test_report_privacy_and_reporter_enforced_from_request_user(self):
        u1 = User.objects.create_user("rep1", "rep1@uni.edu", "StrongPassword!123")
        u2 = User.objects.create_user("rep2", "rep2@uni.edu", "StrongPassword!123")

        c1 = APIClient()
        c1.force_authenticate(user=u1)
        c2 = APIClient()
        c2.force_authenticate(user=u2)

        res = c1.post(
            "/api/reports/",
            {
                "reporter": u2.pk,
                "report_type": "LOST",
                "title": "Blue Wallet",
                "description": "Lost blue leather wallet near campus bookstore.",
                "category": "ACCESSORIES",
                "location": "Bookstore",
                "event_datetime": (timezone.now() - timedelta(hours=2)).isoformat(),
            },
            format="json",
        )
        assert res.status_code == 201
        report_id = res.data["report"]["id"]
        assert Report.objects.get(pk=report_id).reporter == u1

        # Other user cannot inspect private report detail.
        assert c2.get(f"/api/reports/{report_id}/").status_code == 403
        assert c1.get(f"/api/reports/{report_id}/").status_code == 200

    def test_finder_cannot_see_suggested_match_until_claimed(self):
        owner = User.objects.create_user("perm_owner", "po@uni.edu", "StrongPassword!123")
        finder = User.objects.create_user("perm_finder", "pf@uni.edu", "StrongPassword!123")
        outsider = User.objects.create_user("perm_outsider", "px@uni.edu", "StrongPassword!123")

        Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Black Laptop Sleeve",
            description="Lost black neoprene laptop sleeve in CS building.",
            category=Report.Category.BAGS,
            location="CS Building",
            event_datetime=timezone.now() - timedelta(hours=20),
        )
        found = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Black Laptop Sleeve",
            description="Found black neoprene laptop sleeve in CS building.",
            category=Report.Category.BAGS,
            location="CS Building",
            event_datetime=timezone.now() - timedelta(hours=5),
            verification_question="What brand is stitched on the corner?",
        )
        match = generate_matches_for_report(found)[0]

        c_owner = APIClient()
        c_owner.force_authenticate(user=owner)
        c_finder = APIClient()
        c_finder.force_authenticate(user=finder)
        c_outsider = APIClient()
        c_outsider.force_authenticate(user=outsider)

        assert len(c_owner.get("/api/matches/").data) == 1
        assert len(c_finder.get("/api/matches/").data) == 0
        assert c_finder.get(f"/api/matches/{match.pk}/").status_code == 403
        assert c_outsider.get(f"/api/matches/{match.pk}/").status_code == 403

        claim_match(match, owner, "Incase stitched on corner")
        assert len(c_finder.get("/api/matches/").data) == 1
        assert c_finder.get(f"/api/matches/{match.pk}/").status_code == 200
        assert c_outsider.get(f"/api/matches/{match.pk}/").status_code == 403

    def test_notification_isolation_and_read_endpoints(self):
        owner = User.objects.create_user("notif_owner", "no@uni.edu", "StrongPassword!123")
        finder = User.objects.create_user("notif_finder", "nf@uni.edu", "StrongPassword!123")

        Report.objects.create(
            reporter=owner,
            report_type=Report.ReportType.LOST,
            title="Silver Watch",
            description="Lost silver analog wristwatch in engineering building.",
            category=Report.Category.ACCESSORIES,
            location="Engineering Building",
            event_datetime=timezone.now() - timedelta(hours=10),
        )
        found = Report.objects.create(
            reporter=finder,
            report_type=Report.ReportType.FOUND,
            title="Silver Watch",
            description="Found silver analog wristwatch in engineering building.",
            category=Report.Category.ACCESSORIES,
            location="Engineering Building",
            event_datetime=timezone.now() - timedelta(hours=2),
            verification_question="What brand name is on the dial?",
        )
        generate_matches_for_report(found)
        notif = Notification.objects.get(recipient=owner)

        c_finder = APIClient()
        c_finder.force_authenticate(user=finder)
        assert c_finder.post(f"/api/notifications/{notif.pk}/read/").status_code == 403

        c_owner = APIClient()
        c_owner.force_authenticate(user=owner)
        res = c_owner.post(f"/api/notifications/{notif.pk}/read/")
        assert res.status_code == 200
        assert res.data["is_read"] is True

    def test_web_pages_render_for_authenticated_user(self):
        user = User.objects.create_user("web_user", "web@uni.edu", "StrongPassword!123")
        client = Client()
        assert client.get("/").status_code == 200
        assert client.get("/dashboard/").status_code == 302

        client.force_login(user)
        for path in ("/dashboard/", "/reports/new/", "/reports/mine/", "/matches/", "/notifications/"):
            assert client.get(path).status_code == 200
