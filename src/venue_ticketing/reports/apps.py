"""App configuration for reports."""

from django.apps import AppConfig


class ReportsConfig(AppConfig):
    """Sales and entry reports, the daily email and exports."""

    name = "venue_ticketing.reports"
    label = "reports"
