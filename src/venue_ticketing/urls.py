"""Root URL configuration."""

from django.urls import include, path

urlpatterns = [
    path("health/", include("venue_ticketing.health.urls")),
]
