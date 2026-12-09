"""DRF permission classes enforcing strict ownership and workflow visibility."""

from rest_framework import permissions

from reports.models import Match


class IsReporterOrStaff(permissions.BasePermission):
    """Allow access only to the report's creator or staff members."""

    def has_object_permission(self, request, view, obj) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        return request.user.is_staff or obj.reporter_id == request.user.id


class IsAuthorizedMatchViewer(permissions.BasePermission):
    """
    Allow Match retrieval only to authorized participants or staff:
    - LOST owner can view all their matches (including SUGGESTED).
    - FOUND owner can view matches only after a claim has been requested (never SUGGESTED).
    - Unrelated users are denied.
    """

    def has_object_permission(self, request, view, obj: Match) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_staff:
            return True
        if obj.lost_report.reporter_id == request.user.id:
            return True
        if obj.found_report.reporter_id == request.user.id:
            return obj.status not in (
                Match.Status.SUGGESTED,
                Match.Status.REJECTED_BY_OWNER,
            )
        return False


class IsNotificationRecipient(permissions.BasePermission):
    """Allow access only to the notification's recipient."""

    def has_object_permission(self, request, view, obj) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        return obj.recipient_id == request.user.id
