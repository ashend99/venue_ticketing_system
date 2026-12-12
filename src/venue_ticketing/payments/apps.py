"""App configuration for payments."""

from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    """The payments part of the booking path."""

    name = "venue_ticketing.payments"
    label = "payments"
