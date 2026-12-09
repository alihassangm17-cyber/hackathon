"""Django admin configuration for Trackify."""

from django.contrib import admin

from reports.models import Match, Notification, Report
from reports.services.matching import generate_matches_for_report


@admin.action(description="Clear selected high-risk reports and retry matching")
def clear_high_risk_reports_and_match(modeladmin, request, queryset):
    """Mark selected reports as staff-reviewed and run matching for eligible OPEN reports."""
    cleared_count = 0
    total_matches = 0
    for report in queryset:
        if not report.fraud_reviewed:
            report.fraud_reviewed = True
            report.save(update_fields=["fraud_reviewed", "updated_at"])
        cleared_count += 1
        if report.status == Report.Status.OPEN:
            created = generate_matches_for_report(report)
            total_matches += len(created)

    modeladmin.message_user(
        request,
        f"Cleared {cleared_count} report(s) and generated {total_matches} new match suggestion(s).",
    )


@admin.action(description="Clear selected high-risk claims for retry")
def clear_high_risk_claims(modeladmin, request, queryset):
    """Allow owners to retry claims on selected matches after staff clearance."""
    updated = queryset.update(claim_fraud_reviewed=True)
    modeladmin.message_user(
        request,
        f"Cleared claim fraud hold on {updated} match(es). Owners may now retry claiming.",
    )


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "reporter",
        "report_type",
        "category",
        "item_subcategory",
        "custom_category",
        "fraud_score",
        "fraud_level",
        "fraud_reviewed",
        "status",
        "created_at",
    )
    list_filter = ("report_type", "category", "status", "fraud_level", "fraud_reviewed")
    search_fields = (
        "title",
        "description",
        "location",
        "item_subcategory",
        "custom_category",
        "reporter__username",
    )
    readonly_fields = ("image_hash", "image_hist", "fraud_score", "fraud_level", "fraud_reasons", "created_at", "updated_at")
    actions = [clear_high_risk_reports_and_match]


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "lost_report",
        "found_report",
        "score",
        "match_level",
        "status",
        "claim_fraud_level",
        "claim_fraud_reviewed",
        "created_at",
    )
    list_filter = ("status", "match_level", "claim_fraud_level", "claim_fraud_reviewed")
    search_fields = (
        "lost_report__title",
        "found_report__title",
        "lost_report__reporter__username",
        "found_report__reporter__username",
    )
    readonly_fields = (
        "score",
        "match_level",
        "attribute_scores",
        "matching_reasons",
        "confidence_note",
        "claim_fraud_score",
        "claim_fraud_level",
        "claim_fraud_reasons",
        "created_at",
        "updated_at",
    )
    actions = [clear_high_risk_claims]


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "recipient",
        "notification_type",
        "match",
        "title",
        "is_read",
        "created_at",
    )
    list_filter = ("notification_type", "is_read")
    search_fields = ("recipient__username", "title", "message")
    readonly_fields = ("created_at",)
