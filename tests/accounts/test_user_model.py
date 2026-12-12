"""Unit tests for the staff user model."""

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from tests.accounts.factories import make_user
from venue_ticketing.access.models import Role
from venue_ticketing.accounts.models import User

pytestmark = pytest.mark.django_db


def _box_office() -> Role:
    return Role.objects.get(key="box_office")


def test_create_user_lowercases_the_email_and_hashes_the_password() -> None:
    user = User.objects.create_user("Ana.Torres@Example.COM", "a-long-password", _box_office())

    assert user.email == "ana.torres@example.com"
    assert user.password != "a-long-password"
    assert user.check_password("a-long-password")
    assert len(str(user.pk)) == 36  # UUID key


def test_user_is_shown_by_its_email() -> None:
    assert str(make_user(email="ana@example.com")) == "ana@example.com"


def test_create_user_requires_an_email() -> None:
    with pytest.raises(ValueError, match="email"):
        User.objects.create_user("", "a-long-password", _box_office())


def test_create_user_without_a_password_is_unusable() -> None:
    user = User.objects.create_user("a@example.com", None, _box_office())
    assert not user.has_usable_password()


def test_account_locks_after_the_limit_and_the_count_restarts(settings: Any) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 3
    user = make_user()
    now = timezone.now()

    for _ in range(2):
        user.register_failed_login(now)
    assert not user.is_locked(now)

    user.register_failed_login(now)
    assert user.is_locked(now)
    assert user.failed_login_count == 0


def test_lock_expires_after_the_lockout_time(settings: Any) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 1
    settings.AUTH_LOCKOUT_MINUTES = 15
    user = make_user()
    now = timezone.now()
    user.register_failed_login(now)

    assert user.is_locked(now + timedelta(minutes=14))
    assert not user.is_locked(now + timedelta(minutes=16))


def test_reset_clears_failures_and_lock() -> None:
    user = make_user(failed_login_count=3, locked_until=timezone.now() + timedelta(hours=1))
    user.reset_failed_logins()
    user.refresh_from_db()

    assert user.failed_login_count == 0
    assert user.locked_until is None
