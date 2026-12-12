"""App configuration for booking."""

from django.apps import AppConfig


class BookingConfig(AppConfig):
    """The booking part of the booking path."""

    name = "venue_ticketing.booking"
    label = "booking"

    def ready(self) -> None:
        """Send the confirmation email when the outbox delivers ``order.paid``."""
        from venue_ticketing.events.services import subscribe

        from .emails import on_order_paid

        subscribe("order.paid", on_order_paid)
