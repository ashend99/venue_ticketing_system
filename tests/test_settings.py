"""Unit tests for the settings rules."""

import importlib
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured


def _reload_settings(
    monkeypatch: pytest.MonkeyPatch, module: str, database_url: str | None
) -> None:
    """Import a settings module afresh with the given DATABASE_URL."""
    monkeypatch.setenv("DJANGO_SECRET_KEY", "x")
    if database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", database_url)
    for name in ("venue_ticketing.settings.base", module):
        sys.modules.pop(name, None)
    importlib.import_module(module)


def test_dev_settings_fall_back_to_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_settings(monkeypatch, "venue_ticketing.settings.dev", None)
    from venue_ticketing.settings import dev

    assert dev.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert str(dev.DATABASES["default"]["NAME"]).endswith("db.sqlite3")


def test_dev_settings_use_postgres_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_settings(monkeypatch, "venue_ticketing.settings.dev", "postgres://u:p@localhost/db")
    from venue_ticketing.settings import dev

    assert "postgresql" in dev.DATABASES["default"]["ENGINE"]


def test_prod_settings_refuse_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ImproperlyConfigured):
        _reload_settings(monkeypatch, "venue_ticketing.settings.prod", None)


def test_prod_settings_accept_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_settings(monkeypatch, "venue_ticketing.settings.prod", "postgres://u:p@localhost/db")
