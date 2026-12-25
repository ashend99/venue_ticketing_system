"""App configuration for booking."""

from django.apps import AppConfig


class BookingConfig(AppConfig):
    """The booking part of the booking path."""

    name = "venue_ticketing.booking"
    label = "booking"
