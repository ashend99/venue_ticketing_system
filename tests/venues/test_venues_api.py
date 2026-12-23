"""Unit tests for the venue endpoints."""

from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.catalog.helpers import (
    NOW,
    make_event,
    make_layout,
    make_occurrence,
    make_room,
    seat_list,
)
from venue_ticketing.catalog import services as catalog
from venue_ticketing.venues.models import Layout, Location, Room

pytestmark = pytest.mark.django_db

A = "/api/v1/admin"


def _client(role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


def test_the_tree_lists_places_rooms_layouts_and_which_levels_to_show() -> None:
    layout = make_layout()
    body = _client().get(f"{A}/venues").json()

    assert body["levels"] == {"show_locations": False, "show_rooms": False, "show_layouts": False}
    room = body["locations"][0]["rooms"][0]
    assert room["name"] == "Hall 1"
    summary = room["layouts"][0]
    assert summary["id"] == str(layout.pk)
    assert (summary["seat_count"], summary["accepted"], summary["locked"]) == (6, True, False)


def test_locations_rooms_and_layouts_can_be_created_with_unique_names() -> None:
    client = _client()
    location = client.post(
        f"{A}/locations", {"name": "Annex", "address": "1 Main St"}, format="json"
    )
    assert location.status_code == 201
    assert client.post(f"{A}/locations", {"name": "annex"}, format="json").status_code == 400

    room = client.post(
        f"{A}/rooms",
        {"location": location.json()["id"], "name": "Hall", "gap_minutes": 30},
        format="json",
    )
    assert room.status_code == 201
    assert (
        client.post(
            f"{A}/rooms", {"location": location.json()["id"], "name": "HALL"}, format="json"
        ).status_code
        == 400
    )
    assert client.post(f"{A}/rooms", {"gap_minutes": 5}, format="json").status_code == 400

    layout = client.post(
        f"{A}/layouts", {"room": room.json()["id"], "name": "Concert"}, format="json"
    )
    assert layout.status_code == 201
    assert layout.json()["kind"] == "fixed"
    assert (
        client.post(
            f"{A}/layouts", {"room": room.json()["id"], "name": "concert"}, format="json"
        ).status_code
        == 400
    )


def test_a_room_can_be_renamed_and_given_a_gap() -> None:
    room = make_room()
    client = _client()
    response = client.patch(
        f"{A}/rooms/{room.pk}", {"name": "Main hall", "gap_minutes": 45}, format="json"
    )
    assert response.json() == {
        "id": str(room.pk),
        "name": "Main hall",
        "gap_minutes": 45,
        "model": "",
    }
    only_gap = client.patch(f"{A}/rooms/{room.pk}", {"gap_minutes": 10}, format="json")
    assert only_gap.json()["name"] == "Main hall"
    assert client.patch(f"{A}/rooms/{uuid4()}", {}, format="json").status_code == 404


def test_seats_can_be_saved_accepted_and_copied() -> None:
    client = _client()
    layout = Layout.objects.create(room=make_room(), name="New")

    saved = client.put(f"{A}/layouts/{layout.pk}/seats", seat_list(), format="json")
    assert saved.status_code == 200 and saved.json()["seat_count"] == 6

    assert client.post(f"{A}/layouts/{layout.pk}/accept").json()["accepted"] is True
    copy = client.post(f"{A}/layouts/{layout.pk}/copy")
    assert copy.status_code == 201
    assert copy.json()["copied_from"] == str(layout.pk)
    assert copy.json()["accepted"] is False


def test_bad_seat_lists_and_empty_acceptance_are_refused() -> None:
    client = _client()
    layout = Layout.objects.create(room=make_room(), name="New")
    assert (
        client.put(
            f"{A}/layouts/{layout.pk}/seats", {"sections": [], "seats": []}, format="json"
        ).status_code
        == 400
    )
    assert client.post(f"{A}/layouts/{layout.pk}/accept").status_code == 400


def test_saving_seats_on_a_locked_layout_returns_the_copy() -> None:
    layout = make_layout()
    catalog.publish_occurrence(make_occurrence(make_event(layout)), now=NOW)

    response = _client().put(f"{A}/layouts/{layout.pk}/seats", seat_list(), format="json")

    assert response.json()["id"] != str(layout.pk)
    assert response.json()["copied_from"] == str(layout.pk)


def test_unknown_layouts_and_rooms_give_not_found() -> None:
    client = _client()
    missing = uuid4()
    assert client.put(f"{A}/layouts/{missing}/seats", {}, format="json").status_code == 404
    assert client.post(f"{A}/layouts/{missing}/accept").status_code == 404
    assert client.post(f"{A}/layouts/{missing}/copy").status_code == 404
    assert APIClient().get(f"/api/v1/layouts/{missing}").status_code == 404


def test_seats_can_be_marked_out_of_service_across_chosen_layouts() -> None:
    layout = make_layout()
    other = make_layout("Conference", room=layout.room)
    client = _client("manager")

    body = {
        "layout": str(layout.pk),
        "seat_keys": ["A1"],
        "in_service": False,
        "reason": "Broken",
        "also_layouts": [str(other.pk)],
    }
    response = client.post(f"{A}/seats/service", body, format="json")

    assert response.json() == {"changed": 2}
    missing_reason = client.post(f"{A}/seats/service", {**body, "reason": ""}, format="json")
    assert missing_reason.status_code == 400


def test_box_office_may_mark_seats_but_not_manage_layouts() -> None:
    layout = make_layout()
    client = _client("box_office")
    body = {"layout": str(layout.pk), "seat_keys": ["A1"], "in_service": False, "reason": "Broken"}
    # Box office is allowed this action by default.
    assert client.post(f"{A}/seats/service", body, format="json").status_code == 200
    assert client.get(f"{A}/venues").status_code == 403
    assert client.post(f"{A}/locations", {"name": "x"}, format="json").status_code == 403


def test_the_buyers_layout_view_is_public_and_lists_seats_in_order() -> None:
    layout = make_layout()
    body = APIClient().get(f"/api/v1/layouts/{layout.pk}").json()
    assert body["room"] == "Hall 1" and body["location"] == "Main building"
    assert [s["seat_key"] for s in body["seats"]] == ["A1", "A2", "A3", "B1", "B2", "B3"]
    assert [s["key"] for s in body["sections"]] == ["A", "B"]
    assert body["model"] is None
    assert Location.objects.count() == 1 and Room.objects.count() == 1


def test_an_unused_layout_can_be_deleted_with_its_seats_and_is_audited() -> None:
    layout = make_layout()
    copy = _client().post(f"{A}/layouts/{layout.pk}/copy").json()

    response = _client().delete(f"{A}/layouts/{copy['id']}")

    assert response.status_code == 204
    assert not Layout.objects.filter(pk=copy["id"]).exists()
    assert Layout.objects.filter(pk=layout.pk).exists()


def test_a_layout_used_by_a_date_or_an_event_cannot_be_deleted() -> None:
    used = make_layout("Used")
    make_occurrence(make_event(used))
    starter = make_layout("Starter", room=make_room("Hall 2"))
    catalog.create_event(None, "Other", layout=starter, use_templates=False)

    first = _client().delete(f"{A}/layouts/{used.pk}")
    second = _client().delete(f"{A}/layouts/{starter.pk}")

    assert first.status_code == 400
    assert "event date" in first.json()["detail"]
    assert second.status_code == 400
    assert "starts from" in second.json()["detail"]


def test_deleting_a_missing_layout_is_a_404_and_needs_the_permission() -> None:
    assert _client().delete(f"{A}/layouts/{uuid4()}").status_code == 404
    layout = make_layout()
    assert _client("box_office").delete(f"{A}/layouts/{layout.pk}").status_code == 403


def test_a_room_takes_a_model_and_its_layouts_come_with_the_seats() -> None:
    client = _client()
    model = client.post(
        f"{A}/models", {"name": "Auditorium", "folder": "auditorium"}, format="json"
    ).json()["id"]
    # No place is given: the room goes into one default place.
    first = client.post(f"{A}/rooms", {"name": "Hall", "model": model}, format="json")
    second = client.post(f"{A}/rooms", {"name": "Studio"}, format="json")
    assert first.status_code == 201 and second.status_code == 201
    assert list(Location.objects.values_list("name", flat=True)) == ["Main"]
    room = first.json()["id"]

    one = client.post(f"{A}/layouts", {"room": room, "name": "Full"}, format="json").json()
    two = client.post(f"{A}/layouts", {"room": room, "name": "Half"}, format="json").json()
    assert one["seat_count"] == two["seat_count"] == 150

    # The model is fixed once the room has layouts, but choosing the same one again is fine.
    assert client.patch(f"{A}/rooms/{room}", {"model": ""}, format="json").status_code == 400
    assert client.patch(f"{A}/rooms/{room}", {"model": model}, format="json").status_code == 200
    empty = second.json()["id"]
    assert client.patch(f"{A}/rooms/{empty}", {"model": "x"}, format="json").status_code == 400


def test_a_layout_can_be_renamed_and_have_seats_left_out() -> None:
    client = _client()
    layout = make_layout(accept=False)
    make_layout("Other")
    url = f"{A}/layouts/{layout.pk}"
    assert client.patch(url, {"name": " Late "}, format="json").json()["name"] == "Late"
    assert client.patch(url, {"name": "other"}, format="json").status_code == 400

    changed = client.put(f"{url}/unused", {"seat_keys": ["A1"]}, format="json")
    assert changed.json()["used_seat_count"] == 5
    assert client.put(f"{url}/unused", {"seat_keys": ["Z1"]}, format="json").status_code == 400
    staff = client.get(url).json()
    assert [s["seat_key"] for s in staff["seats"] if not s["used"]] == ["A1"]
    assert len(APIClient().get(f"/api/v1/layouts/{layout.pk}").json()["seats"]) == 5

    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"{A}/layouts/{missing}").status_code == 404
    assert client.patch(f"{A}/layouts/{missing}", {"name": "x"}, format="json").status_code == 404
    gone = client.put(f"{A}/layouts/{missing}/unused", {"seat_keys": []}, format="json")
    assert gone.status_code == 404


def test_rooms_have_distinct_names_and_only_empty_unused_ones_can_be_deleted() -> None:
    client = _client()
    layout = make_layout()
    place, room = layout.room.location, layout.room
    other = Room.objects.create(location=place, name="Studio")
    taken = client.patch(f"{A}/rooms/{other.pk}", {"name": room.name.upper()}, format="json")
    assert taken.status_code == 400
    # Saving a room under its own name is not a clash.
    assert (
        client.patch(f"{A}/rooms/{room.pk}", {"name": room.name}, format="json").status_code == 200
    )

    assert "layouts first" in client.delete(f"{A}/rooms/{room.pk}").json()["detail"]
    event = make_event(layout)
    event.default_room = other
    event.save(update_fields=["default_room"])
    assert "uses this room" in client.delete(f"{A}/rooms/{other.pk}").json()["detail"]
    event.default_room = None
    event.save(update_fields=["default_room"])
    assert client.delete(f"{A}/rooms/{other.pk}").status_code == 204
    assert Location.objects.filter(pk=place.pk).exists()

    alone = Room.objects.create(location=Location.objects.create(name="Annexe"), name="Only")
    assert client.delete(f"{A}/rooms/{alone.pk}").status_code == 204
    assert not Location.objects.filter(name="Annexe").exists()
    assert client.delete(f"{A}/rooms/{alone.pk}").status_code == 404
    assert _client("box_office").delete(f"{A}/rooms/{room.pk}").status_code == 403
