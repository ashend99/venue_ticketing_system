"""Root URL configuration."""

from django.urls import include, path

urlpatterns = [
    path("health/", include("venue_ticketing.health.urls")),
    path("api/v1/auth/", include("venue_ticketing.accounts.urls")),
    path("api/v1/admin/", include("venue_ticketing.access.urls")),
    path("api/v1/admin/", include("venue_ticketing.accounts.staff_urls")),
    path("api/v1/admin/", include("venue_ticketing.audit.urls")),
    path("api/v1/admin/", include("venue_ticketing.approvals.urls")),
    path("api/v1/", include("venue_ticketing.core.urls")),
]
