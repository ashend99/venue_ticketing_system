"""Unit tests for the setup checklist and going live."""

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.catalog.helpers import make_layout
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.catalog import services as catalog
from venue_ticketing.core.models import TenantSettings, TermsVersion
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


# ---- how values are read, checked and reported ----------------------------------------------


def test_on_and_off_can_be_sent_as_text_or_as_true_and_false() -> None:
    owner = make_user("owner")
    services.update_settings(
        owner, {"daily_report_enabled": "true", "daily_report_recipients": "a@example.com"}
    )
    assert TenantSettings.load().daily_report_enabled is True
    services.update_settings(owner, {"daily_report_enabled": "False"})
    assert TenantSettings.load().daily_report_enabled is False
    services.update_settings(owner, {"daily_report_enabled": True})
    assert TenantSettings.load().daily_report_enabled is True
    with pytest.raises(SetupError, match="Daily report email: choose on or off"):
        services.update_settings(owner, {"daily_report_enabled": "maybe"})


def test_whole_numbers_can_be_sent_as_text_and_a_bad_one_names_the_field() -> None:
    owner = make_user("owner")
    services.update_settings(owner, {"staff_hold_minutes": " 20 ", "entry_opens_minutes": 90})
    stored = TenantSettings.load()
    assert (stored.staff_hold_minutes, stored.entry_opens_minutes) == (20, 90)
    with pytest.raises(SetupError, match="Minutes staff can hold seats: enter a whole number"):
        services.update_settings(owner, {"staff_hold_minutes": "abc"})


def test_saving_the_same_values_again_changes_nothing_and_writes_no_audit_entry() -> None:
    owner = make_user("owner")
    values = {"staff_hold_minutes": "20", "daily_report_enabled": "false", "time_zone": "UTC"}
    services.update_settings(owner, values)
    before = AuditEntry.objects.count()
    services.update_settings(owner, values)
    assert AuditEntry.objects.count() == before


def test_a_refusal_names_the_field_the_person_sees() -> None:
    owner = make_user("owner")
    with pytest.raises(SetupError, match=r"Time zone: .*Mars/Base"):
        services.update_settings(owner, {"time_zone": "Mars/Base"})
    with pytest.raises(SetupError, match="Support email: Enter a valid email"):
        services.update_settings(owner, {"support_email": "nope"})


def test_report_addresses_are_checked_tidied_and_needed_before_turning_the_report_on() -> None:
    owner = make_user("owner")
    services.update_settings(
        owner, {"daily_report_recipients": "A@Example.com, b@example.com  a@example.com"}
    )
    assert TenantSettings.load().daily_report_recipients == "a@example.com\nb@example.com"
    with pytest.raises(SetupError, match="not-an-address is not a valid email address"):
        services.update_settings(owner, {"daily_report_recipients": "a@example.com not-an-address"})
    services.update_settings(owner, {"daily_report_recipients": ""})
    with pytest.raises(SetupError, match="Add at least one address"):
        services.update_settings(owner, {"daily_report_enabled": True})


def test_changing_the_terms_moves_to_a_new_terms_version() -> None:
    owner = make_user("owner")
    assert TenantSettings.load().terms_version == "1"
    services.update_settings(owner, {"terms_text": "First terms."})
    assert TenantSettings.load().terms_version == "2"
    services.update_settings(owner, {"terms_text": "First terms."})  # no change, no new version
    assert TenantSettings.load().terms_version == "2"
    TenantSettings.objects.update(terms_version="draft")
    services.update_settings(owner, {"terms_text": "Second terms."})
    assert TenantSettings.load().terms_version == "1"


def test_every_version_of_the_terms_is_kept_and_listed_newest_first() -> None:
    owner = make_user("owner")
    services.update_settings(owner, {"terms_text": "First terms."})
    services.update_settings(owner, {"terms_text": "Second terms."})

    history = _client().get(SETUP).json()["terms_history"]

    assert [(h["version"], h["text"]) for h in history] == [
        ("3", "Second terms."),
        ("2", "First terms."),
        ("1", ""),
    ]
    assert str(TermsVersion.objects.get(version="2")) == "Terms version 2"


def test_the_setup_answer_carries_the_drop_down_choices() -> None:
    options = _client().get(SETUP).json()["options"]
    assert "Asia/Colombo" in options["time_zones"] and options["time_zones"][0] == "UTC"
    assert not any(z.startswith(("Etc/", "US/")) for z in options["time_zones"])
    assert {"code": "LKR", "symbol": "Rs."} in options["currencies"]
    assert {"code": "KWD", "symbol": "KD"} in options["currencies"]


def test_buyers_can_read_the_terms_and_the_cancelling_rules_before_paying() -> None:
    services.update_settings(
        make_user("owner"),
        {
            "terms_text": "No refunds after entry.",
            "site_cancellation_enabled": True,
            "site_cancellation_rules": [{"hours_before": 48, "percent": 100}],
        },
    )
    public = APIClient().get("/api/v1/display-settings").json()
    assert public["live"] is False
    assert public["terms_text"] == "No refunds after entry."
    assert public["site_cancellation_enabled"] is True
    assert public["site_cancellation_rules"] == [{"hours_before": 48, "percent": 100}]
    with pytest.raises(SetupError, match="Cancellation windows"):
        services.update_settings(make_user("owner"), {"site_cancellation_rules": [{"x": 1}]})
