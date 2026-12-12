"""App configuration for the core app."""

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Shared building blocks: money, time zones, tenant settings and base models."""

    name = "venue_ticketing.core"
    label = "core"
