"""Unit tests for the health endpoints."""

from unittest import mock

import pytest
from django.test import Client


def test_live_returns_ok_without_touching_other_services() -> None:
    response = Client().get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_ok_when_all_checks_pass() -> None:
    with (
        mock.patch("venue_ticketing.health.checks.check_database", return_value=True),
        mock.patch("venue_ticketing.health.checks.check_cache", return_value=True),
    ):
        response = Client().get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}


@pytest.mark.parametrize(
    ("database_ok", "cache_ok"),
    [(False, True), (True, False), (False, False)],
)
def test_ready_returns_503_when_any_check_fails(database_ok: bool, cache_ok: bool) -> None:
    with (
        mock.patch("venue_ticketing.health.checks.check_database", return_value=database_ok),
        mock.patch("venue_ticketing.health.checks.check_cache", return_value=cache_ok),
    ):
        response = Client().get("/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"


@pytest.mark.postgres
@pytest.mark.django_db
def test_database_check_reaches_real_postgres() -> None:
    """Needs a running PostgreSQL: skipped with ``-m "not postgres"``, run by the pipeline."""
    from venue_ticketing.health.checks import check_database

    assert check_database() is True


def test_cache_check_passes_with_a_working_cache() -> None:
    from venue_ticketing.health.checks import check_cache

    assert check_cache() is True


def test_cache_check_fails_when_the_cache_raises() -> None:
    from venue_ticketing.health.checks import check_cache

    with mock.patch("venue_ticketing.health.checks.cache.set", side_effect=ConnectionError):
        assert check_cache() is False


def test_database_check_fails_when_the_connection_raises() -> None:
    from venue_ticketing.health.checks import check_database

    with mock.patch(
        "venue_ticketing.health.checks.connection.cursor", side_effect=RuntimeError("down")
    ):
        assert check_database() is False
