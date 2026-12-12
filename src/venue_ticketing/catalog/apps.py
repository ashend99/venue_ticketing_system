"""App configuration for events, prices and occurrences."""

from django.apps import AppConfig


class CatalogConfig(AppConfig):
    """What is being shown: events, their prices, and each date and time."""

    name = "venue_ticketing.catalog"
    label = "catalog"
