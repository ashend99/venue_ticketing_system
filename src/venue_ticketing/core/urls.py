"""URLs for the core app, mounted under ``/api/v1/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("display-settings", views.DisplaySettingsView.as_view(), name="display-settings"),
]
