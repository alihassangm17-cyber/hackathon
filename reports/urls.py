"""URL routing for Trackify web interface and REST API."""

from django.urls import path

from reports import api_views, views

urlpatterns = [
    # Web interface
    path("", views.home_view, name="home"),
    path("register/", views.register_view, name="register"),
    path("login/", views.TrackifyLoginView.as_view(), name="login"),
    path("logout/", views.TrackifyLogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("feed/", views.lost_feed_view, name="lost-feed"),
    path("feed/<int:report_id>/", views.lost_feed_detail_view, name="lost-feed-detail"),
    path("reports/new/", views.report_create_view, name="report-create"),
    path("reports/mine/", views.my_reports_view, name="my-reports"),
    path("matches/", views.match_list_view, name="match-list"),
    path("matches/<int:pk>/", views.match_detail_view, name="match-detail"),
    path("matches/<int:pk>/claim/", views.match_claim_view, name="match-claim"),
    path("matches/<int:pk>/decline/", views.match_decline_view, name="match-decline"),
    path("matches/<int:pk>/respond/", views.match_respond_view, name="match-respond"),
    path(
        "matches/<int:pk>/contact-consent/",
        views.match_contact_consent_view,
        name="match-contact-consent",
    ),
    path(
        "matches/<int:pk>/handover/mark/",
        views.match_handover_mark_view,
        name="match-handover-mark",
    ),
    path(
        "matches/<int:pk>/handover/confirm/",
        views.match_handover_confirm_view,
        name="match-handover-confirm",
    ),
    path("matches/<int:pk>/cancel/", views.match_cancel_view, name="match-cancel"),
    path("notifications/", views.notification_list_view, name="notifications"),
    path(
        "notifications/<int:pk>/read/",
        views.notification_mark_read_view,
        name="notification-mark-read",
    ),
    path(
        "notifications/read-all/",
        views.notification_mark_all_read_view,
        name="notification-mark-all-read",
    ),
    # REST API
    path("api/auth/register/", api_views.RegisterAPIView.as_view(), name="api-register"),
    path("api/auth/login/", api_views.LoginAPIView.as_view(), name="api-login"),
    path("api/auth/logout/", api_views.LogoutAPIView.as_view(), name="api-logout"),
    path("api/reports/", api_views.ReportListCreateAPIView.as_view(), name="api-report-list"),
    path("api/feed/lost/", api_views.LostFeedListAPIView.as_view(), name="api-lost-feed"),
    path("api/reports/mine/", api_views.MyReportListAPIView.as_view(), name="api-report-mine"),
    path("api/reports/<int:pk>/", api_views.ReportDetailAPIView.as_view(), name="api-report-detail"),
    path("api/matches/", api_views.MatchListAPIView.as_view(), name="api-match-list"),
    path("api/matches/<int:pk>/", api_views.MatchDetailAPIView.as_view(), name="api-match-detail"),
    path("api/matches/<int:pk>/claim/", api_views.MatchClaimAPIView.as_view(), name="api-match-claim"),
    path(
        "api/matches/<int:pk>/decline/",
        api_views.MatchDeclineAPIView.as_view(),
        name="api-match-decline",
    ),
    path(
        "api/matches/<int:pk>/respond/",
        api_views.MatchRespondAPIView.as_view(),
        name="api-match-respond",
    ),
    path(
        "api/matches/<int:pk>/contact-consent/",
        api_views.MatchContactConsentAPIView.as_view(),
        name="api-match-contact-consent",
    ),
    path(
        "api/matches/<int:pk>/contacts/",
        api_views.MatchContactsAPIView.as_view(),
        name="api-match-contacts",
    ),
    path(
        "api/matches/<int:pk>/handover/mark/",
        api_views.MatchHandoverMarkAPIView.as_view(),
        name="api-match-handover-mark",
    ),
    path(
        "api/matches/<int:pk>/handover/confirm/",
        api_views.MatchHandoverConfirmAPIView.as_view(),
        name="api-match-handover-confirm",
    ),
    path(
        "api/matches/<int:pk>/cancel/",
        api_views.MatchCancelAPIView.as_view(),
        name="api-match-cancel",
    ),
    path(
        "api/notifications/",
        api_views.NotificationListAPIView.as_view(),
        name="api-notification-list",
    ),
    path(
        "api/notifications/<int:pk>/read/",
        api_views.NotificationMarkReadAPIView.as_view(),
        name="api-notification-read",
    ),
    path(
        "api/notifications/read-all/",
        api_views.NotificationMarkAllReadAPIView.as_view(),
        name="api-notification-read-all",
    ),
]
