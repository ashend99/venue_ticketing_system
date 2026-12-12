"""Unit tests for the setup checklist and going live."""

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.catalog.helpers import make_layout
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.catalog import services as catalog
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.tenant_setup import services
from venue_ticketing.tenant_setup.services import SetupError

pytestmark = pytest.mark.django_db

SETUP = "/api/v1/admin/setup"

ORGANISATION = {
    "tenant_name": "Riverside Arts",
    "support_email": "help@example.com",
    "terms_text": "Tickets are non-transferable.",
}


def _client(role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


def _done() -> dict[str, bool]:
    return {item.key: item.done for item in services.checklist()}


def test_a_new_tenant_has_every_required_step_open() -> None:
    assert _done() == {
        "organisation": False,
        "money_and_mail": False,
        "layout": False,
        "price_templates": False,
        "operations": False,
    }
    assert not services.is_live()


def test_each_step_is_done_when_its_work_exists() -> None:
    owner = make_user("owner")
    services.update_settings(owner, ORGANISATION)
    make_layout()
    catalog.add_tier(owner, None, "Standard", 4000)
    make_user("manager")

    done = _done()

    assert (
        done["organisation"] and done["layout"] and done["price_templates"] and done["operations"]
    )
    assert not done["money_and_mail"]


def test_a_layout_counts_only_once_accepted() -> None:
    make_layout(accept=False)
    assert not _done()["layout"]


def test_going_live_is_refused_while_a_required_step_is_open_and_the_message_names_them() -> None:
    owner = make_user("owner")
    with pytest.raises(SetupError, match="Organisation, Rooms and layouts, Price templates"):
        services.go_live(owner)


def test_going_live_works_when_every_available_required_step_is_done() -> None:
    owner = make_user("owner")
    services.update_settings(owner, ORGANISATION)
    make_layout()
    catalog.add_tier(owner, None, "Standard", 4000)

    # Payments are not built yet, so that step is marked unavailable and does not block.
    assert services.open_required() == []
    settings = services.go_live(owner)

    assert settings.went_live_at is not None and services.is_live()
    first = settings.went_live_at
    assert services.go_live(owner).went_live_at == first  # going live twice changes nothing
    assert AuditEntry.objects.filter(action="tenant.went_live").count() == 1


def test_settings_can_be_changed_and_are_checked() -> None:
    owner = make_user("owner")
    settings = services.update_settings(owner, {"currency_code": "USD", "currency_symbol": "$"})
    assert (settings.currency_code, settings.currency_symbol) == ("USD", "$")
    assert AuditEntry.objects.filter(action="settings.updated").count() == 1

    services.update_settings(owner, {"currency_code": "USD"})  # nothing changed: nothing recorded
    assert AuditEntry.objects.filter(action="settings.updated").count() == 1

    with pytest.raises(SetupError, match="not a supported currency"):
        services.update_settings(owner, {"currency_code": "ZZZ"})
    with pytest.raises(SetupError, match="not a valid time zone"):
        services.update_settings(owner, {"time_zone": "Mars/Base"})
    with pytest.raises(SetupError, match="Cannot change"):
        services.update_settings(owner, {"went_live_at": None})
    assert TenantSettings.load().currency_code == "USD"


def test_the_endpoints_work_for_owners_and_are_refused_for_others() -> None:
    client = _client()
    state = client.get(SETUP).json()
    assert state["live"] is False
    assert state["settings"]["currency_code"] == "LKR"
    assert next(i["key"] for i in state["items"]) == "organisation"

    updated = client.patch(SETUP, ORGANISATION, format="json")
    assert updated.status_code == 200
    assert updated.json()["items"][0]["done"] is True
    assert client.patch(SETUP, {"currency_code": "ZZZ"}, format="json").status_code == 400
    assert client.patch(SETUP, ["not", "an", "object"], format="json").status_code == 400

    refused = client.post(f"{SETUP}/go-live")
    assert refused.status_code == 400 and "Still to do" in refused.json()["detail"]

    for role in ("manager", "box_office"):
        other = _client(role)
        assert other.get(SETUP).status_code == 403
        assert other.post(f"{SETUP}/go-live").status_code == 403


def test_going_live_through_the_api() -> None:
    client = _client()
    client.patch(SETUP, ORGANISATION, format="json")
    make_layout()
    client.post(
        "/api/v1/admin/price-templates", {"name": "Standard", "amount_minor": 4000}, format="json"
    )

    response = client.post(f"{SETUP}/go-live")

    assert response.status_code == 200 and response.json()["live"] is True
