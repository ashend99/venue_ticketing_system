"""URLs for events and dates. Admin ones are mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("events", views.EventListView.as_view(), name="admin-events"),
    path("events/<uuid:event_id>", views.EventDetailView.as_view(), name="admin-event"),
    path("events/<uuid:event_id>/tiers", views.TierCreateView.as_view(), name="tier-create"),
    path(
        "events/<uuid:event_id>/section-prices",
        views.SectionPriceView.as_view(),
        name="section-prices",
    ),
    path(
        "events/<uuid:event_id>/occurrences",
        views.OccurrenceCreateView.as_view(),
        name="occurrence-create",
    ),
    path(
        "events/<uuid:event_id>/bulk-schedule",
        views.BulkScheduleView.as_view(),
        name="bulk-schedule",
    ),
    path("events/<uuid:event_id>/drafts", views.DraftsView.as_view(), name="drafts"),
    path("events/<uuid:event_id>/publish-all", views.PublishAllView.as_view(), name="publish-all"),
    path("tiers/<uuid:tier_id>", views.TierDetailView.as_view(), name="tier-detail"),
    path("price-templates", views.PriceTemplateView.as_view(), name="price-templates"),
    path(
        "occurrences/<uuid:occurrence_id>", views.OccurrenceDetailView.as_view(), name="occurrence"
    ),
    path("occurrences/<uuid:occurrence_id>/publish", views.PublishView.as_view(), name="publish"),
    path(
        "occurrences/<uuid:occurrence_id>/unpublish",
        views.UnpublishView.as_view(),
        name="unpublish",
    ),
    path("occurrences/<uuid:occurrence_id>/pause", views.PauseView.as_view(), name="pause"),
    path("occurrences/<uuid:occurrence_id>/resume", views.ResumeView.as_view(), name="resume"),
]

public_urlpatterns = [
    path("events", views.PublicEventListView.as_view(), name="events"),
    path("events/<uuid:event_id>", views.PublicEventDetailView.as_view(), name="event"),
]
