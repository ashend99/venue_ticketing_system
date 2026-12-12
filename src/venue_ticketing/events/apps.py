"""App configuration for the outbox."""

from django.apps import AppConfig


class EventsConfig(AppConfig):
    """Events saved with the change that caused them, delivered afterwards."""

    name = "venue_ticketing.events"
    label = "events"
