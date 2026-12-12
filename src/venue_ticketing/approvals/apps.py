"""App configuration for approvals."""

from django.apps import AppConfig


class ApprovalsConfig(AppConfig):
    """Requests from staff for actions that need a manager's go-ahead."""

    name = "venue_ticketing.approvals"
    label = "approvals"
