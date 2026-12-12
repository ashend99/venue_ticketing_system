"""App configuration for the audit log."""

from django.apps import AppConfig


class AuditConfig(AppConfig):
    """An append-only record of who did what, and when."""

    name = "venue_ticketing.audit"
    label = "audit"
