"""Unit tests for the tenant settings model and its API."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from rest_framework.test import APIClient

from venue_ticketing.core.models import TenantSettings

pytestmark = pytest.mark.django_db


def test_load_creates_defaults_once() -> None:
    first = TenantSettings.load()
    second = TenantSettings.load()

    assert first.pk == second.pk
    assert TenantSettings.objects.count() == 1
    assert first.format_amount(9000) == "Rs. 90.00"


def test_only_one_settings_row_can_exist() -> None:
    TenantSettings.load()
    with pytest.raises(IntegrityError):
        TenantSettings.objects.create(singleton=True)


def test_settings_have_a_readable_name() -> None:
    assert str(TenantSettings.load()) == "Settings for My organisation"


def test_settings_use_uuid_keys_and_timestamps() -> None:
    settings = TenantSettings.load()
    assert len(str(settings.pk)) == 36
    assert settings.created_at <= settings.updated_at


def test_changing_the_currency_changes_every_displayed_amount() -> None:
    settings = TenantSettings.load()
    settings.currency_code = "USD"
    settings.currency_symbol = "$"
    settings.symbol_space = False
    settings.save()

    assert TenantSettings.load().format_amount(9000) == "$90.00"


@pytest.mark.parametrize(
    ("field", "value"),
    [("currency_code", "XXX"), ("time_zone", "Mars/Olympus")],
)
def test_invalid_currency_or_time_zone_is_rejected(field: str, value: str) -> None:
    settings = TenantSettings.load()
    setattr(settings, field, value)
    with pytest.raises(ValidationError):
        settings.full_clean()


def test_separators_must_differ() -> None:
    settings = TenantSettings.load()
    settings.thousands_separator = "."
    settings.decimal_separator = "."
    with pytest.raises(ValidationError):
        settings.full_clean()


def test_display_settings_endpoint_is_public_and_returns_the_format() -> None:
    response = APIClient().get("/api/v1/display-settings")

    assert response.status_code == 200
    body = response.json()
    assert body["currency_code"] == "LKR"
    assert body["currency_symbol"] == "Rs."
    assert body["time_zone"] == "Asia/Colombo"
    assert set(body) == {
        "tenant_name",
        "currency_code",
        "currency_symbol",
        "symbol_position",
        "symbol_space",
        "thousands_separator",
        "decimal_separator",
        "time_zone",
        "support_email",
        "terms_text",
        "terms_version",
        "site_cancellation_enabled",
        "site_cancellation_rules",
        "live",
    }
    assert body["live"] is False


def test_display_settings_endpoint_is_read_only() -> None:
    assert APIClient().post("/api/v1/display-settings", {}).status_code == 405
