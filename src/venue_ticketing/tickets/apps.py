"""App configuration for tickets."""

from django.apps import AppConfig


class TicketsConfig(AppConfig):
    """The tickets part of the booking path."""

    name = "venue_ticketing.tickets"
    label = "tickets"
