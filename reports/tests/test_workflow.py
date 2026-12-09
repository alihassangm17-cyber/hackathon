"""Workflow state machine tests and full 27-step Ali & Sara end-to-end acceptance test."""

from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image, ImageDraw
from rest_framework.test import APIClient

from reports.models import Match, Notification, Report
from reports.services.matching import generate_matches_for_report
from reports.services.workflow import (
    WorkflowPermissionError,
    WorkflowValidationError,
    cancel_match,
    claim_match,
    confirm_receipt,
    decline_match,
    get_shared_contacts,
    give_contact_consent,
    mark_handover,
    respond_to_claim,
)

User = get_user_model()


def _user(username, minutes_ago=60):
    u = User.objects.create_user(
        username=username,
        email=f"{username}@university.edu",
        password="TestPassword!123",
    )
    u.date_joined = timezone.now() - timedelta(minutes=minutes_ago)
    u.save(update_fields=["date_joined"])
    return u


def _setup_pair(owner_name="owner_wf", finder_name="finder_wf"):
    owner = _user(owner_name)
    finder = _user(finder_name)
    lost = Report.objects.create(
        reporter=owner,
        report_type=Report.ReportType.LOST,
        title="Black Samsung Galaxy S23",
        description="Lost black Samsung Galaxy S23 smartphone in university library.",
        category=Report.Category.ELECTRONICS,
        brand_model="Samsung Galaxy S23",
        color="Black",
        location="University Library",
        event_datetime=timezone.now() - timedelta(days=2),
    )
    found = Report.objects.create(
        reporter=finder,
        report_type=Report.ReportType.FOUND,
        title="Black Samsung Smartphone",
        description="Found black Samsung Galaxy S23 smartphone in university library.",
        category=Report.Category.ELECTRONICS,
        brand_model="Samsung Galaxy S23",
        color="Black",
        location="University Library",
        event_datetime=timezone.now() - timedelta(hours=12),
        verification_question="What sticker is on the back case?",
    )
    matches = generate_matches_for_report(found)
    pair_matches = [m for m in matches if m.lost_report_id == lost.pk]
    assert len(pair_matches) == 1
    return owner, finder, lost, found, pair_matches[0]


@pytest.mark.django_db
class TestWorkflowRules:
    def test_owner_can_claim_and_finder_or_unrelated_cannot(self):
        owner, finder, _, _, match = _setup_pair("o1", "f1")
        outsider = _user("outsider1")

        with pytest.raises(WorkflowPermissionError):
            claim_match(match, finder, "Blue sticker")
        with pytest.raises(WorkflowPermissionError):
            claim_match(match, outsider, "Blue sticker")

        claimed = claim_match(match, owner, "Blue sticker")
        assert claimed.status == Match.Status.CLAIM_REQUESTED
        assert claimed.lost_report.status == Report.Status.CLAIM_PENDING
        assert claimed.found_report.status == Report.Status.CLAIM_PENDING

    def test_finder_can_accept_and_reject_and_owner_cannot_respond(self):
        owner, finder, _, _, match = _setup_pair("o2", "f2")
        claim_match(match, owner, "Blue sticker")

        with pytest.raises(WorkflowPermissionError):
            respond_to_claim(match, owner, "accept")

        rejected = respond_to_claim(match, finder, "reject")
        assert rejected.status == Match.Status.REJECTED_BY_FINDER
        assert rejected.lost_report.status == Report.Status.OPEN
        assert rejected.found_report.status == Report.Status.OPEN

        # New match can be accepted.
        owner2, finder2, _, _, match2 = _setup_pair("o2b", "f2b")
        claim_match(match2, owner2, "Blue sticker")
        approved = respond_to_claim(match2, finder2, "accept")
        assert approved.status == Match.Status.APPROVED

    def test_contact_visibility_requires_both_consents(self):
        owner, finder, _, _, match = _setup_pair("o3", "f3")
        claim_match(match, owner, "Blue sticker")
        respond_to_claim(match, finder, "accept")

        with pytest.raises(WorkflowPermissionError):
            get_shared_contacts(match, owner)

        give_contact_consent(match, owner, True, "Meet at Library Gate")
        match.refresh_from_db()
        assert match.status == Match.Status.APPROVED
        with pytest.raises(WorkflowPermissionError):
            get_shared_contacts(match, finder)

        give_contact_consent(match, finder, True, "Available at 2pm")
        match.refresh_from_db()
        assert match.status == Match.Status.CONTACT_SHARED

        contacts = get_shared_contacts(match, owner)
        assert contacts["owner"]["email"] == owner.email
        assert contacts["finder"]["email"] == finder.email
        assert contacts["finder"]["contact_note"] == "Available at 2pm"

    def test_handover_receipt_resolution_and_cancelling_other_suggestions(self):
        owner, finder, _lost, _found, match = _setup_pair("o4", "f4")
        other_finder = _user("f4_other")
        other_found = Report.objects.create(
            reporter=other_finder,
            report_type=Report.ReportType.FOUND,
            title="Black Samsung Galaxy S23",
            description="Found black Samsung Galaxy S23 smartphone in university library.",
            category=Report.Category.ELECTRONICS,
            brand_model="Samsung Galaxy S23",
            color="Black",
            location="University Library",
            event_datetime=timezone.now() - timedelta(hours=10),
            verification_question="What wallpaper is set?",
        )
        other_matches = generate_matches_for_report(other_found)
        assert len(other_matches) == 1
        other_match = other_matches[0]

        claim_match(match, owner, "Blue sticker")
        # Claimed report cannot be claimed through another active suggestion.
        with pytest.raises(WorkflowValidationError):
            claim_match(other_match, owner, "Mountain wallpaper")

        respond_to_claim(match, finder, "accept")
        give_contact_consent(match, owner, True, "")
        give_contact_consent(match, finder, True, "")

        # Owner cannot mark handover; outsider cannot confirm receipt.
        with pytest.raises(WorkflowPermissionError):
            mark_handover(match, owner)

        handed = mark_handover(match, finder)
        assert handed.status == Match.Status.HANDOVER_PENDING
        assert handed.lost_report.status == Report.Status.CLAIM_PENDING

        outsider = _user("outsider4")
        with pytest.raises(WorkflowPermissionError):
            confirm_receipt(match, outsider)

        # Normal user cannot cancel after HANDOVER_PENDING.
        with pytest.raises(WorkflowValidationError):
            cancel_match(match, owner)

        completed = confirm_receipt(match, owner)
        assert completed.status == Match.Status.COMPLETED
        assert completed.lost_report.status == Report.Status.RESOLVED
        assert completed.found_report.status == Report.Status.RESOLVED

        other_match.refresh_from_db()
        assert other_match.status == Match.Status.CANCELLED

    def test_invalid_transitions_and_cancel_before_handover(self):
        owner, finder, _, _, match = _setup_pair("o5", "f5")
        with pytest.raises(WorkflowValidationError):
            mark_handover(match, finder)
        with pytest.raises(WorkflowValidationError):
            confirm_receipt(match, owner)

        claim_match(match, owner, "Blue sticker")
        cancelled = cancel_match(match, finder)
        assert cancelled.status == Match.Status.CANCELLED
        assert cancelled.lost_report.status == Report.Status.OPEN
        assert cancelled.found_report.status == Report.Status.OPEN

        # Decline test on fresh pair.
        owner2, _, _, _, match2 = _setup_pair("o5b", "f5b")
        declined = decline_match(match2, owner2)
        assert declined.status == Match.Status.REJECTED_BY_OWNER


@pytest.mark.django_db
def test_end_to_end_ali_and_sara_acceptance_scenario():
    """Complete 27-step end-to-end acceptance test through REST API."""
    ali_client = APIClient()
    sara_client = APIClient()
    outsider_client = APIClient()

    # 1. Ali registers.
    res = ali_client.post(
        "/api/auth/register/",
        {"username": "ali", "email": "ali@university.edu", "password": "StrongPassword!2026"},
        format="json",
    )
    assert res.status_code == 201
    ali_token = res.data["token"]
    ali_client.credentials(HTTP_AUTHORIZATION=f"Token {ali_token}")

    # 2. Sara registers.
    res = sara_client.post(
        "/api/auth/register/",
        {"username": "sara", "email": "sara@university.edu", "password": "StrongPassword!2026"},
        format="json",
    )
    assert res.status_code == 201
    sara_token = res.data["token"]
    sara_client.credentials(HTTP_AUTHORIZATION=f"Token {sara_token}")

    # Unrelated outsider registers.
    res = outsider_client.post(
        "/api/auth/register/",
        {"username": "zain", "email": "zain@university.edu", "password": "StrongPassword!2026"},
        format="json",
    )
    assert res.status_code == 201
    outsider_client.credentials(HTTP_AUTHORIZATION=f"Token {res.data['token']}")

    # Age accounts slightly so claim isn't blocked if anything adds up (though single claim is LOW).
    now = timezone.now()

    # 3. Ali creates a LOST phone report.
    lost_time = (now - timedelta(days=2)).isoformat()
    res = ali_client.post(
        "/api/reports/",
        {
            "report_type": "LOST",
            "title": "Black Samsung Galaxy S23 Smartphone",
            "description": "Lost my black Samsung smartphone in the university library reading room.",
            "category": "ELECTRONICS",
            "brand_model": "Samsung Galaxy S23",
            "color": "Black",
            "distinctive_features": "Small blue sticker on the back",
            "location": "University Library",
            "event_datetime": lost_time,
        },
        format="json",
    )
    assert res.status_code == 201
    lost_id = res.data["report"]["id"]
    # 4. Verify the report is saved.
    assert Report.objects.filter(pk=lost_id, report_type=Report.ReportType.LOST).exists()

    # 5. Sara creates a FOUND phone report with a photograph and private verification question.
    img = Image.new("RGB", (200, 300), color=(20, 25, 35))
    draw = ImageDraw.Draw(img)
    draw.ellipse([70, 180, 130, 240], fill=(37, 99, 235))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    photo = SimpleUploadedFile("sara_phone.jpg", buf.getvalue(), content_type="image/jpeg")

    found_time = (now - timedelta(hours=6)).isoformat()
    res = sara_client.post(
        "/api/reports/",
        {
            "report_type": "FOUND",
            "title": "Black Samsung Smartphone",
            "description": "Found a black Samsung mobile phone in the university library reading room.",
            "category": "ELECTRONICS",
            "brand_model": "Samsung Galaxy S23",
            "color": "Black",
            "distinctive_features": "Small blue sticker on back",
            "location": "University Library",
            "event_datetime": found_time,
            "verification_question": "What sticker is attached to the back of the phone?",
            "image": photo,
        },
        format="multipart",
    )
    assert res.status_code == 201
    found_id = res.data["report"]["id"]

    # 6-8. Verify immediate matching, calculated score, and Match creation.
    assert len(res.data["suggestions"]) == 1
    match_data = res.data["suggestions"][0]
    match_id = match_data["id"]
    assert float(match_data["score"]) >= 80.0
    assert Match.objects.filter(pk=match_id, lost_report_id=lost_id, found_report_id=found_id).exists()

    # 9. Verify Ali receives MATCH_FOUND notification.
    res = ali_client.get("/api/notifications/")
    assert res.status_code == 200
    assert any(n["notification_type"] == Notification.NotificationType.MATCH_FOUND for n in res.data)

    # 10. Verify verification question appears in Ali's suggestion (and Sara does NOT see SUGGESTED).
    res = ali_client.get(f"/api/matches/{match_id}/")
    assert res.status_code == 200
    assert res.data["found_report"]["verification_question"] == (
        "What sticker is attached to the back of the phone?"
    )
    assert sara_client.get(f"/api/matches/{match_id}/").status_code == 403

    # 11-12. Ali submits the verification answer -> CLAIM_REQUESTED.
    res = ali_client.post(
        f"/api/matches/{match_id}/claim/",
        {"answer": "A small blue sticker is attached to the back."},
        format="json",
    )
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.CLAIM_REQUESTED

    # 13. Verify Sara receives CLAIM_REQUESTED notification.
    res = sara_client.get("/api/notifications/")
    assert res.status_code == 200
    assert any(n["notification_type"] == Notification.NotificationType.CLAIM_REQUESTED for n in res.data)

    # 14. Sara reviews the answer.
    res = sara_client.get(f"/api/matches/{match_id}/")
    assert res.status_code == 200
    assert "blue sticker" in res.data["claim_answer"].lower()

    # 15-16. Sara accepts -> APPROVED.
    res = sara_client.post(
        f"/api/matches/{match_id}/respond/",
        {"decision": "accept"},
        format="json",
    )
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.APPROVED

    # 17-19. Ali & Sara provide contact consent -> CONTACT_SHARED.
    res = ali_client.post(
        f"/api/matches/{match_id}/contact-consent/",
        {"consent": True, "contact_note": "Meet at Library main desk at 3pm"},
        format="json",
    )
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.APPROVED
    assert ali_client.get(f"/api/matches/{match_id}/contacts/").status_code == 403

    res = sara_client.post(
        f"/api/matches/{match_id}/contact-consent/",
        {"consent": True, "contact_note": "Confirmed for 3pm at Library main desk"},
        format="json",
    )
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.CONTACT_SHARED

    # 20-21. Both participants can access contacts; unrelated user cannot.
    ali_contacts = ali_client.get(f"/api/matches/{match_id}/contacts/")
    sara_contacts = sara_client.get(f"/api/matches/{match_id}/contacts/")
    outsider_contacts = outsider_client.get(f"/api/matches/{match_id}/contacts/")
    assert ali_contacts.status_code == 200
    assert sara_contacts.status_code == 200
    assert ali_contacts.data["finder"]["email"] == "sara@university.edu"
    assert sara_contacts.data["owner"]["email"] == "ali@university.edu"
    assert outsider_contacts.status_code == 403

    # 22-23. Sara marks the item handed over -> HANDOVER_PENDING.
    res = sara_client.post(f"/api/matches/{match_id}/handover/mark/")
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.HANDOVER_PENDING

    # 24-26. Ali confirms receipt -> Match COMPLETED and both Reports RESOLVED.
    res = ali_client.post(f"/api/matches/{match_id}/handover/confirm/")
    assert res.status_code == 200
    assert res.data["status"] == Match.Status.COMPLETED

    assert Report.objects.get(pk=lost_id).status == Report.Status.RESOLVED
    assert Report.objects.get(pk=found_id).status == Report.Status.RESOLVED

    # 27. Verify Sara receives RECOVERY_COMPLETED notification.
    res = sara_client.get("/api/notifications/")
    assert res.status_code == 200
    assert any(
        n["notification_type"] == Notification.NotificationType.RECOVERY_COMPLETED for n in res.data
    )
