"""Phase 2 gate: a tenant sets up a room, a layout, a multi-date event, and publishes."""

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.catalog.helpers import seat_list
from venue_ticketing.catalog.models import OccurrenceSeat

pytestmark = pytest.mark.django_db

A = "/api/v1/admin"


def test_a_tenant_sets_up_a_room_a_layout_and_an_event_with_several_dates_and_publishes() -> None:
    owner = APIClient()
    owner.force_authenticate(make_user("owner"))

    # Organisation, room and layout.
    owner.patch(
        f"{A}/setup",
        {
            "tenant_name": "Riverside Arts",
            "support_email": "help@example.com",
            "terms_text": "Terms.",
        },
        format="json",
    )
    place = owner.post(f"{A}/locations", {"name": "Main building"}, format="json").json()
    room = owner.post(
        f"{A}/rooms", {"location": place["id"], "name": "Hall 1", "gap_minutes": 30}, format="json"
    ).json()
    layout = owner.post(
        f"{A}/layouts", {"room": room["id"], "name": "Concert"}, format="json"
    ).json()
    owner.put(f"{A}/layouts/{layout['id']}/seats", seat_list(), format="json")
    owner.post(f"{A}/layouts/{layout['id']}/accept")

    # Price templates, then an event that starts from them.
    owner.post(f"{A}/price-templates", {"name": "Front", "amount_minor": 5000}, format="json")
    owner.post(f"{A}/price-templates", {"name": "Back", "amount_minor": 3000}, format="json")
    event = owner.post(
        f"{A}/events", {"name": "Spring concert", "layout": layout["id"]}, format="json"
    ).json()
    tiers = {t["name"]: t["id"] for t in event["tiers"]}
    owner.put(
        f"{A}/events/{event['id']}/section-prices",
        {"layout": layout["id"], "assignments": {"A": [tiers["Front"]], "B": [tiers["Back"]]}},
        format="json",
    )

    # Several dates, in bulk, then publish each.
    owner.patch(f"{A}/events/{event['id']}", {"schedule_mode": "multiple"}, format="json")
    bulk = owner.post(
        f"{A}/events/{event['id']}/bulk-schedule",
        {
            "days": ["2030-03-01", "2030-03-02"],
            "start_times": ["10:00", "18:00"],
            "duration_minutes": 120,
        },
        format="json",
    )
    assert bulk.json() == {"created": 4}
    dates = owner.get(f"{A}/events/{event['id']}").json()["occurrences"]
    for date in dates:
        assert owner.post(f"{A}/occurrences/{date['id']}/publish").status_code == 200

    # The tenant can go live, and buyers see the event with every date and no private data.
    assert owner.get(f"{A}/setup").json()["items"][2]["done"] is True
    assert owner.post(f"{A}/setup/go-live").status_code == 200

    public = APIClient().get(f"/api/v1/events/{event['id']}").json()
    assert len(public["occurrences"]) == 4
    assert {o["sale_status"] for o in public["occurrences"]} == {"on_sale"}
    assert {t["amount_display"] for t in public["tiers"]} == {"Rs. 50.00", "Rs. 30.00"}
    assert OccurrenceSeat.objects.count() == 4 * 6  # every date has its own seats
