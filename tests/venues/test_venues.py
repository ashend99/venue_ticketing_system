"""Unit tests for places, rooms, layouts and seats."""

from collections.abc import Callable
from typing import Any

import pytest

from tests.accounts.factories import make_user
from tests.catalog.helpers import (
    NOW,
    make_event,
    make_layout,
    make_occurrence,
    make_room,
    seat_list,
)
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.catalog import services as catalog
from venue_ticketing.venues import services
from venue_ticketing.venues.models import Layout, Location, Room, Seat
from venue_ticketing.venues.services import VenueError

pytestmark = pytest.mark.django_db


def test_str_names() -> None:
    layout = make_layout()
    assert str(layout.room.location) == "Main building"
    assert str(layout.room) == "Main building / Hall 1"
    assert str(layout) == "Hall 1 / Concert"
    assert str(layout.sections.first()) == "Front"
    assert str(layout.seats.first()) == "A1"


def test_a_seat_list_creates_sections_and_seats_in_order() -> None:
    layout = make_layout()
    assert layout.sections.count() == 2
    assert list(layout.seats.values_list("seat_key", flat=True)) == [
        "A1",
        "A2",
        "A3",
        "B1",
        "B2",
        "B3",
    ]
    assert AuditEntry.objects.filter(action="layout.seats_imported").exists()


def _drop_seats(data: dict[str, Any]) -> None:
    data.pop("seats")


def _empty_seats(data: dict[str, Any]) -> None:
    data["seats"] = []


def _repeat_section(data: dict[str, Any]) -> None:
    data["sections"].append({"key": "A", "name": "Again"})


def _blank_section(data: dict[str, Any]) -> None:
    data["sections"].append({"key": "", "name": "x"})


def _repeat_seat(data: dict[str, Any]) -> None:
    data["seats"].append(dict(data["seats"][0]))


def _blank_seat_key(data: dict[str, Any]) -> None:
    data["seats"][0]["seat_key"] = ""


def _unknown_section(data: dict[str, Any]) -> None:
    data["seats"][0]["section"] = "Z"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_drop_seats, "needs 'sections'"),
        (_empty_seats, "no seats"),
        (_repeat_section, "appears twice"),
        (_blank_section, "key and a name"),
        (_repeat_seat, "appears twice"),
        (_blank_seat_key, "seat key"),
        (_unknown_section, "not listed"),
    ],
)
def test_a_bad_seat_list_is_refused_before_anything_is_saved(
    mutate: Callable[[dict[str, Any]], None], message: str
) -> None:
    layout = Layout.objects.create(room=make_room(), name="New")
    data = seat_list()
    mutate(data)
    with pytest.raises(VenueError, match=message):
        services.apply_seat_list(layout, data)
    assert not layout.seats.exists()
    assert not layout.sections.exists()


def test_too_many_seats_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "MAX_SEATS_PER_LAYOUT", 2)
    layout = Layout.objects.create(room=make_room(), name="New")
    with pytest.raises(VenueError, match="at most 2"):
        services.apply_seat_list(layout, seat_list())


def test_saving_again_updates_by_key_and_never_deletes_seats() -> None:
    layout = make_layout()
    data = seat_list(rows=1, per_row=2)
    data["seats"][0]["row"] = "Z"
    services.apply_seat_list(layout, data)
    assert layout.seats.count() == 6  # the other four were left alone
    assert layout.seats.get(seat_key="A1").row_label == "Z"


def test_accepting_needs_seats_and_is_idempotent() -> None:
    empty = Layout.objects.create(room=make_room(), name="Empty")
    with pytest.raises(VenueError, match="needs seats"):
        services.accept_layout(empty)
    layout = make_layout(name="Other", accept=False)
    first = services.accept_layout(layout).accepted_at
    assert services.accept_layout(layout).accepted_at == first


def test_a_locked_layout_is_copied_when_edited() -> None:
    layout = make_layout()
    occurrence = make_occurrence(make_event(layout))
    assert not services.is_locked(layout)
    catalog.publish_occurrence(occurrence, now=NOW)
    assert services.is_locked(layout)

    data = seat_list()
    data["seats"].append({"seat_key": "C1", "section": "B"})
    changed = services.apply_seat_list(layout, data)

    assert changed.pk != layout.pk
    assert changed.copied_from == layout
    assert changed.seats.count() == 7
    assert layout.seats.count() == 6  # the locked layout never moves
    assert changed.accepted_at is None


def test_a_paused_occurrence_also_locks_and_drafts_do_not() -> None:
    layout = make_layout()
    occurrence = make_occurrence(make_event(layout))
    assert services.editable_layout(layout) == layout
    catalog.publish_occurrence(occurrence, now=NOW)
    catalog.set_paused(occurrence, True)
    assert services.editable_layout(layout) != layout


def test_a_copy_keeps_keys_and_broken_seats_and_gets_a_free_name() -> None:
    layout = make_layout()
    services.set_service_status(layout, ["A1"], False, "Broken", make_user("manager"))

    first = services.copy_layout(layout)
    second = services.copy_layout(layout)

    assert (first.name, second.name) == ("Concert (copy)", "Concert (copy) 2")
    assert first.seats.get(seat_key="A1").service_status == Seat.OUT_OF_SERVICE
    assert first.seats.count() == 6
    assert first.sections.count() == 2
    assert services.copy_layout(layout, "Named").name == "Named"


def test_marking_seats_out_of_service_needs_a_reason_and_is_audited() -> None:
    layout = make_layout()
    user = make_user("manager")
    with pytest.raises(VenueError, match="why"):
        services.set_service_status(layout, ["A1"], False, " ", user)

    changed = services.set_service_status(layout, ["A1", "A2"], False, "Broken arm", user)

    assert changed == 2
    seat = layout.seats.get(seat_key="A1")
    assert seat.service_status == Seat.OUT_OF_SERVICE
    assert seat.service_reason == "Broken arm"
    assert seat.service_changed_by == user
    assert AuditEntry.objects.filter(action="seat.service_changed").exists()

    services.set_service_status(layout, ["A1"], True, "", user)
    seat.refresh_from_db()
    assert seat.service_status == Seat.IN_SERVICE
    assert seat.service_reason == ""


def test_service_status_can_cover_other_layouts_of_the_same_room_only() -> None:
    layout = make_layout()
    other = make_layout(name="Conference", room=layout.room)
    elsewhere = make_layout(name="Concert", room=make_room("Hall 2"))
    user = make_user("manager")

    assert services.other_layouts_with_keys(layout, ["A1"]) == [other]

    services.set_service_status(layout, ["A1"], False, "Broken", user, also_layouts=[other])
    assert other.seats.get(seat_key="A1").service_status == Seat.OUT_OF_SERVICE
    assert elsewhere.seats.get(seat_key="A1").service_status == Seat.IN_SERVICE

    with pytest.raises(VenueError, match="same room"):
        services.set_service_status(layout, ["A1"], False, "x", user, also_layouts=[elsewhere])


def test_levels_with_one_choice_are_hidden() -> None:
    layout = make_layout()
    assert services.levels_to_show() == {
        "show_locations": False,
        "show_rooms": False,
        "show_layouts": False,
    }

    make_layout(name="Conference", room=layout.room)
    assert services.levels_to_show()["show_layouts"] is True

    Room.objects.create(location=layout.room.location, name="Hall 2")
    assert services.levels_to_show()["show_rooms"] is True

    Location.objects.create(name="Annex")
    assert services.levels_to_show()["show_locations"] is True


def test_a_layout_starts_with_every_seat_of_the_rooms_model() -> None:
    room = make_room()
    room.room_model = services.register_model("Auditorium", "auditorium")
    room.save()
    layout = services.create_layout(room, " Full house ")
    assert layout.name == "Full house"
    assert layout.seats.count() == 150
    assert [s.name for s in layout.sections.all()] == ["Front", "Back"]
    first = layout.seats.get(seat_key="A1")
    assert None not in (first.x, first.y, first.z)
    # A second layout in the same room is independent of the first.
    other = services.create_layout(room, "Half")
    services.set_unused_seats(other, ["A1"])
    assert other.seats.get(seat_key="A1").excluded
    assert not layout.seats.get(seat_key="A1").excluded


def test_left_out_seats_are_replaced_copied_and_block_accepting_an_empty_layout() -> None:
    layout = make_layout(accept=False)
    services.set_unused_seats(layout, ["A1", "A2"])
    services.set_unused_seats(layout, ["B1"])
    assert list(layout.seats.filter(excluded=True).values_list("seat_key", flat=True)) == ["B1"]
    assert services.copy_layout(layout).seats.get(seat_key="B1").excluded
    with pytest.raises(VenueError, match="not in this layout"):
        services.set_unused_seats(layout, ["Z9"])
    services.set_unused_seats(layout, ["A1", "A2", "A3", "B1", "B2", "B3"])
    with pytest.raises(VenueError, match="needs seats"):
        services.accept_layout(layout)


def test_a_layout_that_dates_use_is_copied_before_seats_are_left_out() -> None:
    layout = make_layout()
    catalog.publish_occurrence(make_occurrence(make_event(layout)), now=NOW)
    assert services.set_unused_seats(layout, []).pk == layout.pk
    changed = services.set_unused_seats(layout, ["A1"])
    assert changed.pk != layout.pk
    assert not layout.seats.get(seat_key="A1").excluded


def test_left_out_seats_are_not_sold() -> None:
    layout = make_layout()
    services.set_unused_seats(layout, ["A1"])
    occurrence = make_occurrence(make_event(layout))
    catalog.publish_occurrence(occurrence, now=NOW)
    assert occurrence.seats.count() == 5
    assert len(catalog.availability_string(occurrence)) == 5


def test_seat_positions_are_saved() -> None:
    layout = Layout.objects.create(room=make_room(), name="Hall")
    data = seat_list()
    data["seats"][0].update({"x": -1.5, "y": 0.6, "z": 2.0})
    services.apply_seat_list(layout, data)
    first = layout.seats.get(seat_key="A1")
    assert (first.x, first.y, first.z) == (-1.5, 0.6, 2.0)
