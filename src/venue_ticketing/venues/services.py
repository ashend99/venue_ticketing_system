"""Rules for places, rooms, layouts and seats."""

from typing import Any

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record

from .models import Layout, Location, Room, Seat, Section

# Published and paused occurrences both hold the layout in place.
LOCKING_STATUSES = ("published", "paused")
MAX_SEATS_PER_LAYOUT = 50_000


class VenueError(Exception):
    """A change to places, rooms or layouts that the rules do not allow."""


def is_locked(layout: Layout) -> bool:
    """A layout used by a published occurrence is locked: its seats may not change.

    Args:
        layout: The seat layout concerned.

    Returns:
        True when a published showing uses the layout.
    """
    return layout.occurrences.filter(status__in=LOCKING_STATUSES).exists()


@transaction.atomic
def copy_layout(layout: Layout, name: str | None = None) -> Layout:
    """Copy a layout with all its sections and seats.

    Seats keep their keys, broken seats stay out of service, and the copy starts unaccepted.

    Args:
        layout: The seat layout concerned.
        name: Name for the copy, or None for the default.

    Returns:
        The new layout.
    """
    base = (name or f"{layout.name} (copy)").strip()
    final, number = base, 2
    while Layout.objects.filter(room=layout.room, name=final).exists():
        final = f"{base} {number}"
        number += 1
    copy = Layout.objects.create(
        room=layout.room,
        name=final,
        kind=layout.kind,
        package_version=layout.package_version,
        copied_from=layout,
    )
    sections = {
        old.pk: Section.objects.create(
            layout=copy, key=old.key, name=old.name, sort_order=old.sort_order
        )
        for old in layout.sections.all()
    }
    Seat.objects.bulk_create(
        [
            Seat(
                layout=copy,
                seat_key=seat.seat_key,
                section=sections[seat.section_id],
                row_label=seat.row_label,
                seat_label=seat.seat_label,
                sort_order=seat.sort_order,
                x=seat.x,
                y=seat.y,
                z=seat.z,
                service_status=seat.service_status,
                service_reason=seat.service_reason,
                service_changed_at=seat.service_changed_at,
                service_changed_by=seat.service_changed_by,
            )
            for seat in layout.seats.all()
        ]
    )
    return copy


def editable_layout(layout: Layout) -> Layout:
    """Return the layout itself, or a fresh copy of it when it is locked.

    Args:
        layout: The seat layout concerned.

    Returns:
        The layout itself, or a copy when it is locked.
    """
    return copy_layout(layout) if is_locked(layout) else layout


def _validate_seat_list(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check a seat list and raise a VenueError for the first problem found.

    Args:
        data: The seat list as sent: a dict with "sections" and "seats".

    Returns:
        The cleaned sections and seats.
    """
    sections = data.get("sections")
    seats = data.get("seats")
    if not isinstance(sections, list) or not isinstance(seats, list):
        raise VenueError("The seat list needs 'sections' and 'seats'.")
    if not seats:
        raise VenueError("The seat list has no seats.")
    if len(seats) > MAX_SEATS_PER_LAYOUT:
        raise VenueError(f"A layout can have at most {MAX_SEATS_PER_LAYOUT} seats.")
    section_keys: set[str] = set()
    for section in sections:
        key = str(section.get("key", "")).strip()
        if not key or not str(section.get("name", "")).strip():
            raise VenueError("Every section needs a key and a name.")
        if key in section_keys:
            raise VenueError(f"Section {key} appears twice.")
        section_keys.add(key)
    seat_keys: set[str] = set()
    for seat in seats:
        key = str(seat.get("seat_key", "")).strip()
        if not key or len(key) > 64:
            raise VenueError("Every seat needs a seat key of 1 to 64 characters.")
        if key in seat_keys:
            raise VenueError(f"Seat key {key} appears twice.")
        seat_keys.add(key)
        if seat.get("section") not in section_keys:
            raise VenueError(f"Seat {key} is in a section that is not listed.")
    return sections, seats


@transaction.atomic
def apply_seat_list(layout: Layout, data: dict[str, Any], user: User | None = None) -> Layout:
    """Add or update a layout's sections and seats from a seat list.

    Everything is checked before anything is saved. Seats are matched by ``seat_key``; seats missing
    from the list are left alone, because a seat that has been sold must never vanish. A locked
    layout is copied first, and the copy is changed. Returns the layout that changed.

    Args:
        layout: The seat layout concerned.
        data: The seat list: a dict with "sections" and "seats".
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The layout holding the seats (a copy when the original was locked).
    """
    sections_data, seats_data = _validate_seat_list(data)
    target = editable_layout(layout)
    sections = {}
    for order, item in enumerate(sections_data):
        section, _ = Section.objects.update_or_create(
            layout=target,
            key=str(item["key"]).strip(),
            defaults={"name": str(item["name"]).strip(), "sort_order": order},
        )
        sections[section.key] = section
    existing = {seat.seat_key: seat for seat in target.seats.all()}
    new_seats = []
    for order, item in enumerate(seats_data):
        key = str(item["seat_key"]).strip()
        values = {
            "section": sections[item["section"]],
            "row_label": str(item.get("row", ""))[:20],
            "seat_label": str(item.get("number", ""))[:20],
            "sort_order": order,
            "x": item.get("x"),
            "y": item.get("y"),
            "z": item.get("z"),
        }
        if key in existing:
            seat = existing[key]
            for field, value in values.items():
                setattr(seat, field, value)
            seat.save()
        else:
            new_seats.append(Seat(layout=target, seat_key=key, **values))
    Seat.objects.bulk_create(new_seats)
    record(
        user,
        "layout.seats_imported",
        f"Saved {len(seats_data)} seats on {target.name}",
        target,
        {"copied": target.pk != layout.pk},
    )
    return target


@transaction.atomic
def accept_layout(layout: Layout, user: User | None = None) -> Layout:
    """The tenant accepts a prepared layout. Only layouts with seats can be accepted.

    Args:
        layout: The seat layout concerned.
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The accepted layout.
    """
    if not layout.seats.exists():
        raise VenueError("A layout needs seats before it can be accepted.")
    if layout.accepted_at is None:
        layout.accepted_at = timezone.now()
        layout.save(update_fields=["accepted_at", "updated_at"])
        record(user, "layout.accepted", f"Accepted layout {layout.name}", layout)
    return layout


@transaction.atomic
def set_service_status(
    layout: Layout,
    seat_keys: list[str],
    in_service: bool,
    reason: str,
    user: User,
    also_layouts: list[Layout] | None = None,
) -> int:
    """Mark seats out of service, or back in service, on this layout and any chosen others.

    Other layouts must belong to the same room. Returns how many seat rows changed.

    Args:
        layout: The seat layout concerned.
        seat_keys: Keys of the seats to change.
        in_service: True to put the seats back in service, False to take them out.
        reason: Why they are out of service.
        user: The staff user making the change (recorded in the audit log).
        also_layouts: Other layouts of the room to change the same seats on.

    Returns:
        Number of seats changed.
    """
    reason = reason.strip()
    if not in_service and not reason:
        raise VenueError("Say why the seat is out of service.")
    layouts = [layout, *(also_layouts or [])]
    if any(other.room_id != layout.room_id for other in layouts):
        raise VenueError("Other layouts must be in the same room.")
    status = Seat.IN_SERVICE if in_service else Seat.OUT_OF_SERVICE
    changed = Seat.objects.filter(layout__in=layouts, seat_key__in=seat_keys).update(
        service_status=status,
        service_reason="" if in_service else reason[:200],
        service_changed_at=timezone.now(),
        service_changed_by=user,
    )
    record(
        user,
        "seat.service_changed",
        f"{len(seat_keys)} seat(s) {'back in service' if in_service else 'out of service'}",
        layout,
        {"seat_keys": seat_keys, "reason": reason, "layouts": [str(x.pk) for x in layouts]},
    )
    return changed


def other_layouts_with_keys(layout: Layout, seat_keys: list[str]) -> list[Layout]:
    """Other layouts of the room that share these seat keys (offered when marking seats broken).

    Args:
        layout: The seat layout concerned.
        seat_keys: Keys of the seats to look for.

    Returns:
        The other layouts that contain all those seat keys.
    """
    return list(
        Layout.objects.filter(room=layout.room, seats__seat_key__in=seat_keys)
        .exclude(pk=layout.pk)
        .distinct()
    )


def levels_to_show() -> dict[str, Any]:
    """Which choices the screens should offer. A level with one choice is never shown.

    Returns:
        A dict saying which levels (location, room, layout) the screens should show.
    """
    locations = Location.objects.annotate(room_count=Count("rooms")).order_by("name")
    return {
        "show_locations": locations.count() > 1,
        "show_rooms": any(loc.room_count > 1 for loc in locations),
        "show_layouts": any(
            room.layout_count > 1 for room in Room.objects.annotate(layout_count=Count("layouts"))
        ),
    }
