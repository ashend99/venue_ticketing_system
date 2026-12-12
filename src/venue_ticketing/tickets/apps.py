"""App configuration for tickets."""

from django.apps import AppConfig


class TicketsConfig(AppConfig):
    """The tickets part of the booking path."""

    name = "venue_ticketing.tickets"
    label = "tickets"

    def ready(self) -> None:
        """Register the scanner header with the API schema generator."""
        from . import schema  # noqa: F401
