"""Root URL configuration."""

from django.urls import include, path

from venue_ticketing.catalog.urls import public_urlpatterns as public_catalog_urls
from venue_ticketing.central.urls import (
    admin_urlpatterns as central_admin_urls,
    ingest_urlpatterns as central_ingest_urls,
)
from venue_ticketing.central.views import central_metrics
from venue_ticketing.observability.views import metrics
from venue_ticketing.tickets.urls import scanner_urlpatterns, staff_urlpatterns
from venue_ticketing.venues.urls import public_urlpatterns as public_venue_urls

urlpatterns = [
    path("metrics", metrics, name="metrics"),
    path("central/metrics", central_metrics, name="central-metrics"),
    path("health/", include("venue_ticketing.health.urls")),
    path("api/v1/auth/", include("venue_ticketing.accounts.urls")),
    path("api/v1/admin/", include("venue_ticketing.access.urls")),
    path("api/v1/admin/", include("venue_ticketing.accounts.staff_urls")),
    path("api/v1/admin/", include("venue_ticketing.audit.urls")),
    path("api/v1/admin/", include("venue_ticketing.approvals.urls")),
    path("api/v1/admin/", include("venue_ticketing.venues.urls")),
    path("api/v1/admin/", include("venue_ticketing.catalog.urls")),
    path("api/v1/admin/", include("venue_ticketing.tenant_setup.urls")),
    path("api/v1/admin/", include("venue_ticketing.booking.staff_urls")),
    path("api/v1/admin/", include(staff_urlpatterns)),
    path("api/v1/admin/", include("venue_ticketing.reports.urls")),
    path("api/v1/admin/", include(central_admin_urls)),
    path("api/v1/", include(central_ingest_urls)),
    path("api/v1/", include(scanner_urlpatterns)),
    path("api/v1/", include(public_venue_urls)),
    path("api/v1/", include(public_catalog_urls)),
    path("api/v1/", include("venue_ticketing.booking.urls")),
    path("api/v1/", include("venue_ticketing.payments.urls")),
    path("api/v1/", include("venue_ticketing.core.urls")),
]
