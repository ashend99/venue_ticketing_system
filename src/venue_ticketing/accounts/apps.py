"""App configuration for staff accounts."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Staff users, sign-in and the second sign-in step."""

    name = "venue_ticketing.accounts"
    label = "accounts"
