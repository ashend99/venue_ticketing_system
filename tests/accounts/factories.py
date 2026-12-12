"""Test data builders for accounts."""

from typing import Any, cast

import factory
from django.contrib.auth.hashers import make_password

from venue_ticketing.access.models import Role
from venue_ticketing.accounts.models import User

DEFAULT_PASSWORD = "correct-horse-battery"


class UserFactory(factory.django.DjangoModelFactory):
    """Builds a staff user with a known password."""

    class Meta:
        model = User

    email = factory.Sequence(lambda n: f"staff{n}@example.com")
    name = factory.Faker("name")
    password = factory.LazyFunction(lambda: make_password(DEFAULT_PASSWORD))


def make_user(role: str = "box_office", **overrides: Any) -> User:
    """Create and save a staff user with the named built-in role (default: box office)."""
    return cast(User, UserFactory(role=Role.objects.get(key=role), **overrides))
