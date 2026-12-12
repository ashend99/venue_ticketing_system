"""URLs for setup, mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("setup", views.SetupView.as_view(), name="setup"),
    path("setup/go-live", views.GoLiveView.as_view(), name="go-live"),
]
