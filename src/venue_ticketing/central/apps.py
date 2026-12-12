"""App configuration for the central admin."""

from django.apps import AppConfig


class CentralConfig(AppConfig):
    """The control plane: tenants, their events and health, packages and releases."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "venue_ticketing.central"
    label = "central"
