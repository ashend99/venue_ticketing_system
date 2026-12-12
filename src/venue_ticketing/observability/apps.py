"""App configuration for logging and metrics."""

from django.apps import AppConfig


class ObservabilityConfig(AppConfig):
    """Request IDs, structured logs and metrics. Nothing here ever records personal data."""

    name = "venue_ticketing.observability"
    label = "observability"
