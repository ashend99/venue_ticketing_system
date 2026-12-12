"""App configuration for roles and permissions."""

from typing import Any

from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _seed_roles(sender: AppConfig, **kwargs: Any) -> None:
    """After migrations, make sure the built-in roles and every permission row exist.

    Args:
        sender: The app config that finished migrating.
        kwargs: Other signal arguments, ignored.
    """
    from .services import ensure_builtin_roles

    ensure_builtin_roles()


class AccessConfig(AppConfig):
    """Roles, their permissions, and the checks that use them."""

    name = "venue_ticketing.access"
    label = "access"

    def ready(self) -> None:
        """Connect the seeding step so it runs after every ``migrate``."""
        post_migrate.connect(_seed_roles, sender=self)
