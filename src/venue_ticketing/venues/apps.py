"""App configuration for places, rooms and layouts."""

from django.apps import AppConfig


class VenuesConfig(AppConfig):
    """Locations, rooms, seating layouts and their seats."""

    name = "venue_ticketing.venues"
    label = "venues"
