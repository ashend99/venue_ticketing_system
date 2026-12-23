"""Rules for places, rooms, layouts and seats."""

from typing import Any

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record

from . import model_files
from .models import Layout, Location, Room, RoomModel, Seat, Section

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


def _model_name(name: str, ignore: RoomModel | None = None) -> str:
    """Check a model name is given and not already used.

    Args:
        name: The name typed.
        ignore: The model being renamed, which may keep its own name.

    Returns:
        The trimmed name.
    """
    name = name.strip()
    if not name:
        raise VenueError("Give the model a name.")
    others = RoomModel.objects.filter(name__iexact=name)
    if ignore:
        others = others.exclude(pk=ignore.pk)
    if others.exists():
        raise VenueError("That model name is already used.")
    return name


@transaction.atomic
def register_model(name: str, folder: str, user: User | None = None) -> RoomModel:
    """Register a model folder under a name, so rooms can use it.

    Args:
        name: What people will see.
        folder: The folder in the model directory.
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The registered model.

    Raises:
        VenueError: When the name is taken, or the folder is registered or unusable.
    """
    name = _model_name(name)
    if RoomModel.objects.filter(folder=folder).exists():
        raise VenueError("That folder is already registered.")
    try:
        model_files.read_folder(folder)
    except model_files.ModelFileError as error:
        raise VenueError(str(error)) from error
    model = RoomModel.objects.create(name=name, folder=folder)
    record(user, "model.registered", f"Registered model {name}", model)
    return model


@transaction.atomic
def rename_model(model: RoomModel, name: str, user: User | None = None) -> RoomModel:
    """Give a registered model another name.

    Args:
        model: The model concerned.
        name: The new name.
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The model.
    """
    model.name = _model_name(name, ignore=model)
    model.save(update_fields=["name", "updated_at"])
    record(user, "model.renamed", f"Renamed model to {model.name}", model)
    return model


@transaction.atomic
def remove_model(model: RoomModel, user: User | None = None) -> None:
    """Take a model off the register. Its files stay where they are.

    Args:
        model: The model concerned.
        user: The staff user making the change (recorded in the audit log).

    Raises:
        VenueError: When a room uses it.
    """
    if model.rooms.exists():
        raise VenueError("A room uses this model, so it cannot be removed.")
    record(user, "model.removed", f"Removed model {model.name}", model)
    model.delete()


@transaction.atomic
def delete_layout(layout: Layout, user: User | None = None) -> None:
    """Delete a layout and its seats, unless an event or a date still uses it.

    A layout that any date (draft, published, cancelled or past) points at must stay, because the
    tickets sold for it refer to its seats. Copies made from it keep working.

    Args:
        layout: The seat layout concerned.
        user: The staff user making the change (recorded in the audit log).

    Raises:
        VenueError: When a date or an event's default layout uses it.
    """
    from venue_ticketing.catalog.models import Event

    if layout.occurrences.exists():
        raise VenueError("This layout is used by an event date, so it cannot be deleted.")
    if Event.objects.filter(default_layout=layout).exists():
        raise VenueError("An event starts from this layout, so it cannot be deleted.")
    record(user, "layout.deleted", f"Deleted layout {layout.name}", layout)
    # A section refuses to go while it has seats, so the seats are removed first.
    layout.seats.all().delete()
    layout.delete()


@transaction.atomic
def delete_room(room: Room, user: User | None = None) -> None:
    """Delete an empty room. A place left with no rooms goes with it.

    Args:
        room: The room concerned.
        user: The staff user making the change (recorded in the audit log).

    Raises:
        VenueError: When the room still has layouts, or a date or an event uses it.
    """
    from venue_ticketing.catalog.models import Event

    if room.layouts.exists():
        raise VenueError("Delete this room's layouts first.")
    if room.occurrences.exists() or Event.objects.filter(default_room=room).exists():
        raise VenueError("An event or a date uses this room, so it cannot be deleted.")
    record(user, "room.deleted", f"Deleted room {room.name}", room)
    location = room.location
    room.delete()
    if not location.rooms.exists():
        location.delete()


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
                excluded=seat.excluded,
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
def create_layout(
    room: Room, name: str, kind: str = Layout.FIXED, user: User | None = None
) -> Layout:
    """Add a layout to a room, starting with every seat of the room's model.

    Args:
        room: The room concerned.
        name: The layout's name.
        kind: ``Layout.FIXED`` or ``Layout.DYNAMIC``.
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The new layout.
    """
    layout = Layout.objects.create(room=room, name=name.strip(), kind=kind)
    if room.room_model:
        try:
            seats = model_files.read_folder(room.room_model.folder)
        except model_files.ModelFileError as error:
            raise VenueError(str(error)) from error
        return apply_seat_list(layout, seats, user)
    return layout


@transaction.atomic
def set_unused_seats(layout: Layout, seat_keys: list[str], user: User | None = None) -> Layout:
    """Say which seats a layout leaves out. Every other seat is used.

    A layout that dates already use is copied first, so those dates keep their seats.

    Args:
        layout: The seat layout concerned.
        seat_keys: The seats to leave out.
        user: The staff user making the change (recorded in the audit log).

    Returns:
        The layout holding the change (a copy when the original was locked).

    Raises:
        VenueError: When a seat key is not in the layout.
    """
    unknown = set(seat_keys) - set(layout.seats.values_list("seat_key", flat=True))
    if unknown:
        raise VenueError(f"Seat {sorted(unknown)[0]} is not in this layout.")
    # Saving the same choice again must not copy a layout that is in use.
    if set(seat_keys) == set(layout.seats.filter(excluded=True).values_list("seat_key", flat=True)):
        return layout
    target = editable_layout(layout)
    target.seats.filter(seat_key__in=seat_keys).update(excluded=True)
    target.seats.exclude(seat_key__in=seat_keys).update(excluded=False)
    record(
        user,
        "layout.seats_left_out",
        f"Left out {len(set(seat_keys))} seats on {target.name}",
        target,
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
    if not layout.seats.filter(excluded=False).exists():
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
