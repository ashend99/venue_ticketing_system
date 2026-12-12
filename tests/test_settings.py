"""Unit tests for the settings rules."""

import importlib
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured


def _reload_settings(
    monkeypatch: pytest.MonkeyPatch, module: str, database_url: str | None
) -> None:
    """Import a settings module afresh with the given DATABASE_URL."""
    # Ignore any local .env file so the test only sees the values set here.
    monkeypatch.setattr("environ.Env.read_env", lambda *args, **kwargs: None)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "x")
    if database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", database_url)
    for name in ("venue_ticketing.settings.base", module):
        sys.modules.pop(name, None)
    importlib.import_module(module)


def test_dev_settings_require_a_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ImproperlyConfigured):
        _reload_settings(monkeypatch, "venue_ticketing.settings.dev", None)


def test_dev_settings_use_the_configured_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_settings(monkeypatch, "venue_ticketing.settings.dev", "postgres://u:p@localhost/db")
    from venue_ticketing.settings import dev

    assert "postgresql" in dev.DATABASES["default"]["ENGINE"]


def test_prod_settings_refuse_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ImproperlyConfigured):
        _reload_settings(monkeypatch, "venue_ticketing.settings.prod", "sqlite:///db.sqlite3")


def test_prod_settings_accept_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_settings(monkeypatch, "venue_ticketing.settings.prod", "postgres://u:p@localhost/db")
