"""Database-backed in-app notification service."""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError

from reports.models import Match, Notification


def create_notification(
    recipient,
    match: Match,
    notification_type: str,
    title: str,
    message: str,
) -> tuple[Notification, bool]:
    """Create a notification idempotently for (recipient, match, notification_type)."""
    safe_title = title[:180]
    try:
        notification, created = Notification.objects.get_or_create(
            recipient=recipient,
            match=match,
            notification_type=notification_type,
            defaults={
                "title": safe_title,
                "message": message,
            },
        )
        return notification, created
    except IntegrityError:
        notification = Notification.objects.get(
            recipient=recipient,
            match=match,
            notification_type=notification_type,
        )
        return notification, False


def get_unread_count(user) -> int:
    """Return the count of unread notifications for an authenticated user."""
    if not user or not getattr(user, "is_authenticated", False):
        return 0
    return Notification.objects.filter(recipient=user, is_read=False).count()


def mark_notification_read(notification: Notification, user) -> Notification:
    """Mark a single notification as read if the user is its recipient."""
    if notification.recipient_id != user.id:
        raise PermissionDenied("You do not have permission to modify this notification.")
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return notification


def mark_all_notifications_read(user) -> int:
    """Mark all unread notifications for the given user as read."""
    return Notification.objects.filter(recipient=user, is_read=False).update(is_read=True)
