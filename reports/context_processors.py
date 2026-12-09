"""Template context processors for Trackify."""

from reports.services.notifications import get_unread_count


def unread_notifications(request):
    """Expose unread notification count to all templates for the navbar badge."""
    return {
        "unread_notification_count": get_unread_count(getattr(request, "user", None)),
    }
