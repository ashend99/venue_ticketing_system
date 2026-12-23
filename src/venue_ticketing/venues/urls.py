"""URLs for places and layouts. Admin ones are mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("venues", views.VenueTreeView.as_view(), name="venues"),
    path("locations", views.LocationCreateView.as_view(), name="location-create"),
    path("rooms", views.RoomCreateView.as_view(), name="room-create"),
    path("rooms/<uuid:room_id>", views.RoomDetailView.as_view(), name="room-detail"),
    path("layouts", views.LayoutCreateView.as_view(), name="layout-create"),
    path("layouts/<uuid:layout_id>", views.LayoutDetailView.as_view(), name="layout-detail"),
    path("layouts/<uuid:layout_id>/seats", views.SeatListView.as_view(), name="layout-seats"),
    path("layouts/<uuid:layout_id>/accept", views.AcceptLayoutView.as_view(), name="layout-accept"),
    path("layouts/<uuid:layout_id>/copy", views.CopyLayoutView.as_view(), name="layout-copy"),
    path("layouts/<uuid:layout_id>/unused", views.UnusedSeatsView.as_view(), name="layout-unused"),
    path("models", views.ModelListView.as_view(), name="models"),
    path("models/<uuid:model_id>", views.ModelDetailView.as_view(), name="model-detail"),
    path(
        "models/folders/<str:folder>",
        views.ModelPreviewView.as_view(),
        name="model-preview",
    ),
    path("seats/service", views.SeatServiceView.as_view(), name="seat-service"),
]

public_urlpatterns = [
    path("room-models/<str:folder>/model.glb", views.model_file, name="room-model-file"),
    path("layouts/<uuid:layout_id>", views.PublicLayoutView.as_view(), name="layout-public"),
]
