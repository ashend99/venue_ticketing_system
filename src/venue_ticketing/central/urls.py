"""Central admin URLs. Tenants call ``central/ingest/*``; staff use ``admin/central/*``."""

from django.urls import path

from . import views

ingest_urlpatterns = [
    path("central/ingest/events", views.IngestEventsView.as_view()),
    path("central/ingest/heartbeat", views.IngestHeartbeatView.as_view()),
]

admin_urlpatterns = [
    path("central/tenants", views.TenantListView.as_view()),
    path("central/tenants/<uuid:tenant_id>", views.TenantDetailView.as_view()),
    path("central/packages", views.PackageListView.as_view()),
    path("central/packages/<uuid:package_id>", views.PackageDetailView.as_view()),
    path("central/releases", views.ReleaseListView.as_view()),
    path("central/rollouts/<uuid:rollout_id>/approve", views.RolloutApproveView.as_view()),
    path("central/feed", views.FeedView.as_view()),
]
