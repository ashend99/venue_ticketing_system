"""Staff reservations: seats kept for a named person, before or after a showing is published.

A reservation made on a draft is saved here and the seats are created already reserved at publish
(see ``catalog.services.publish_occurrence``). On a published showing the seat rows are locked and
marked reserved at once. Two staff cannot reserve one seat: the occurrence row is locked while
reserving, and the database refuses a second active reservation of the same seat.

A reservation never outlasts the showing's sales closing time. A job warns the person who made it
24 hours before it ends and releases it when it does.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import (
    Occurrence,
    OccurrenceSeat,
    Reservation,
    ReservationSeat,
)
from venue_ticketing.catalog.services import db_now
from venue_ticketing.venues.models import Seat

from . import emails
from .models import Hold
from .services import BookingError, _set_lock_timeout, seat_is_free

WARNING_BEFORE = timedelta(hours=24)
# Reservations can be made, and kept, on a showing in these states.
_OPEN = (Occurrence.DRAFT, Occurrence.PUBLISHED, Occurrence.PAUSED)


def effective_end(reservation: Reservation) -> datetime:
    """When a reservation really ends: its own end date, or the sales closing time if earlier.

    Args:
        reservation: The reservation concerned.

    Returns:
        The moment the seats go back on sale.
    """
    return min(reservation.ends_at, reservation.occurrence.sales_close_at)


def _locked_occurrence(occurrence_id: UUID) -> Occurrence:
    """Load a showing with a row lock, so reservations of one showing never race.

    Args:
        occurrence_id: Primary key of the showing.

    Returns:
        The locked showing.
    """
    occurrence = Occurrence.objects.select_for_update().filter(pk=occurrence_id).first()
    if occurrence is None:
        raise BookingError("not_found", "We could not find that date.", status=404)
    return occurrence


def seat_range(occurrence_id: UUID, first_key: str, last_key: str) -> list[str]:
    """The seat keys from one seat to another, in the layout's seat order ("F1 to F20").

    Args:
        occurrence_id: Primary key of the showing.
        first_key: Key of the first seat of the range.
        last_key: Key of the last seat of the range.

    Returns:
        The keys of every seat from the first to the last, inclusive.
    """
    occurrence = Occurrence.objects.filter(pk=occurrence_id).select_related("layout").first()
    if occurrence is None:
        raise BookingError("not_found", "We could not find that date.", status=404)
    keys = list(
        occurrence.layout.seats.filter(excluded=False)
        .order_by("sort_order", "seat_key")
        .values_list("seat_key", flat=True)
    )
    if first_key not in keys or last_key not in keys:
        raise BookingError("seat_unavailable", "That seat does not exist.", [first_key, last_key])
    start, end = sorted((keys.index(first_key), keys.index(last_key)))
    return keys[start : end + 1]


@transaction.atomic
def reserve(
    user: User | None,
    occurrence_id: UUID,
    seat_keys: list[str],
    holder_name: str,
    ends_at: datetime,
    note: str = "",
    now: datetime | None = None,
) -> Reservation:
    """Keep seats for a named person until an end date.

    Args:
        user: The staff user reserving (recorded in the audit log).
        occurrence_id: Primary key of the showing, which may still be a draft.
        seat_keys: Keys of the seats to reserve.
        holder_name: Who the seats are for (a VIP, sponsor, press or a group).
        ends_at: When the reservation ends; never later than the sales closing time.
        note: Optional note for other staff.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The new reservation.
    """
    _set_lock_timeout()
    now = now or db_now()
    occurrence = _locked_occurrence(occurrence_id)
    if occurrence.status not in _OPEN:
        raise BookingError(
            "showing_not_open", "Seats cannot be reserved on this date any more.", status=409
        )
    if not holder_name.strip():
        raise BookingError("holder_required", "Say who the seats are for.")
    if not seat_keys:
        raise BookingError("no_seats", "Choose at least one seat.")
    if len(set(seat_keys)) != len(seat_keys):
        raise BookingError("duplicate_seats", "A seat was chosen twice.")
    if ends_at <= now:
        raise BookingError("reservation_ends_early", "The end date must be in the future.")
    if ends_at > occurrence.sales_close_at:
        raise BookingError(
            "reservation_too_long", "A reservation cannot last past the time sales close."
        )

    seats = {
        s.seat_key: s for s in Seat.objects.filter(layout=occurrence.layout_id, excluded=False)
    }
    missing = [key for key in seat_keys if key not in seats]
    if missing:
        raise BookingError("seat_unavailable", "Some seats do not exist.", missing, 409)
    # Seats that are not in service cannot be kept for anyone.
    failing = [key for key in seat_keys if seats[key].service_status != Seat.IN_SERVICE]
    already = set(
        ReservationSeat.objects.filter(
            occurrence=occurrence, seat_key__in=seat_keys, ended_at__isnull=True
        ).values_list("seat_key", flat=True)
    )
    failing += [key for key in seat_keys if key in already and key not in failing]

    rows: dict[str, OccurrenceSeat] = {}
    if occurrence.status != Occurrence.DRAFT:
        # Lock the seat rows in one fixed order, as holds do, so the two never wait in a circle.
        found = (
            OccurrenceSeat.objects.select_for_update(of=("self",))
            .select_related("seat")
            .filter(occurrence=occurrence, seat__seat_key__in=seat_keys)
            .order_by("id")
        )
        rows = {row.seat.seat_key: row for row in found}
        failing += [
            key
            for key in seat_keys
            if key not in failing and (key not in rows or not seat_is_free(rows[key], now))
        ]
    if failing:
        raise BookingError("seat_unavailable", "Some seats are not available.", failing, 409)

    reservation = Reservation.objects.create(
        occurrence=occurrence,
        holder_name=holder_name.strip(),
        note=note.strip(),
        ends_at=ends_at,
        created_by=user,
    )
    try:
        with transaction.atomic():
            ReservationSeat.objects.bulk_create(
                [
                    ReservationSeat(
                        reservation=reservation,
                        occurrence=occurrence,
                        seat=seats[key],
                        seat_key=key,
                    )
                    for key in seat_keys
                ]
            )
    except IntegrityError as error:  # pragma: no cover - the checks above catch this first
        raise BookingError(
            "seat_unavailable", "Some seats are not available.", seat_keys, 409
        ) from error
    # A hold that ran out on a seat is marked expired, as when a buyer takes the seat.
    lapsed = {row.hold_id for row in rows.values() if row.hold_id is not None}
    Hold.objects.filter(pk__in=lapsed, status=Hold.ACTIVE).update(status=Hold.EXPIRED)
    for row in rows.values():
        row.status = OccurrenceSeat.RESERVED
        row.reservation_id = reservation.pk
        row.hold_id = None
        row.held_until = None
        row.save(update_fields=["status", "reservation_id", "hold_id", "held_until", "updated_at"])
    record(
        user,
        "reservation.created",
        f"Reserved {len(seat_keys)} seat(s) for {reservation.holder_name}",
        reservation,
        {"seats": seat_keys, "ends_at": ends_at.isoformat()},
    )
    return reservation


def active_seats(reservation: Reservation) -> list[ReservationSeat]:
    """The seats of a reservation that are still kept.

    Args:
        reservation: The reservation concerned.

    Returns:
        Its seats that were not converted, released or run out.
    """
    return list(reservation.seats.filter(ended_at__isnull=True).order_by("seat__sort_order"))


def end_seats(
    reservation: Reservation, seats: Iterable[ReservationSeat], outcome: str, now: datetime
) -> None:
    """Finish some seats of a reservation, and close the reservation when none are left.

    A released or expired seat on a published showing goes back on sale. A converted seat is moved
    on by the caller (it becomes part of an order), so its row is left alone here.

    Args:
        reservation: The reservation, already locked by the caller.
        seats: The active seats to finish.
        outcome: How they end: converted, released or expired.
        now: The time the seats ended.
    """
    chosen = list(seats)
    if outcome != ReservationSeat.CONVERTED:
        OccurrenceSeat.objects.filter(
            reservation_id=reservation.pk,
            seat_id__in=[s.seat_id for s in chosen],
            status=OccurrenceSeat.RESERVED,
        ).update(status=OccurrenceSeat.AVAILABLE, reservation_id=None)
    ReservationSeat.objects.filter(pk__in=[s.pk for s in chosen]).update(
        ended_at=now, outcome=outcome
    )
    if not reservation.seats.filter(ended_at__isnull=True).exists():
        converted = reservation.seats.filter(outcome=ReservationSeat.CONVERTED).exists()
        reservation.status = (
            Reservation.CONVERTED
            if converted
            else (
                Reservation.EXPIRED if outcome == ReservationSeat.EXPIRED else Reservation.RELEASED
            )
        )
        reservation.ended_at = now
        reservation.save(update_fields=["status", "ended_at", "updated_at"])


def lock_active(reservation_id: UUID) -> Reservation:
    """Load an active reservation with a row lock, or raise.

    Args:
        reservation_id: Primary key of the reservation.

    Returns:
        The locked reservation, with its showing loaded.
    """
    reservation = (
        Reservation.objects.select_for_update(of=("self",))
        .select_related("occurrence")
        .filter(pk=reservation_id)
        .first()
    )
    if reservation is None:
        raise BookingError("not_found", "We could not find that reservation.", status=404)
    if reservation.status != Reservation.ACTIVE:
        raise BookingError(
            "reservation_not_active", "That reservation has already ended.", status=409
        )
    return reservation


@transaction.atomic
def release(
    user: User | None,
    reservation_id: UUID,
    seat_keys: list[str] | None = None,
    now: datetime | None = None,
) -> Reservation:
    """Give the seats of a reservation back to sale: all of them, or only the ones named.

    Args:
        user: The staff user releasing (recorded in the audit log).
        reservation_id: Primary key of the reservation.
        seat_keys: Seats to release; None releases every seat still kept.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The reservation after the release.
    """
    _set_lock_timeout()
    now = now or db_now()
    reservation = lock_active(reservation_id)
    # The showing is locked first, in the same order as reserving.
    _locked_occurrence(reservation.occurrence_id)
    seats = active_seats(reservation)
    if seat_keys is not None:
        unknown = [key for key in seat_keys if key not in {s.seat_key for s in seats}]
        if unknown:
            raise BookingError("seat_unavailable", "Those seats are not reserved.", unknown, 409)
        seats = [s for s in seats if s.seat_key in seat_keys]
    end_seats(reservation, seats, ReservationSeat.RELEASED, now)
    record(
        user,
        "reservation.released",
        f"Released {len(seats)} seat(s) kept for {reservation.holder_name}",
        reservation,
        {"seats": [s.seat_key for s in seats]},
    )
    return reservation


def release_for_occurrence(occurrence: Occurrence, now: datetime) -> int:
    """Release every active reservation of a showing that is being cancelled or postponed.

    The caller holds the showing's lock.

    Args:
        occurrence: The showing being stopped.
        now: The time the reservations ended.

    Returns:
        Number of reservations released.
    """
    count = 0
    for reservation in Reservation.objects.select_for_update(of=("self",)).filter(
        occurrence=occurrence, status=Reservation.ACTIVE
    ):
        end_seats(reservation, active_seats(reservation), ReservationSeat.RELEASED, now)
        record(
            None,
            "reservation.released",
            f"Released the reservation for {reservation.holder_name}: the date was stopped",
            reservation,
        )
        count += 1
    return count


def expire_due(now: datetime | None = None) -> dict[str, int]:
    """Housekeeping: warn 24 hours before a reservation ends, and release the ones that ended.

    Availability does not depend on this running for a closed showing, but a reserved seat only
    comes back on sale once this has released it.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Counts of reservations released and warned.
    """
    now = now or db_now()
    released = warned = 0
    due = Reservation.objects.filter(status=Reservation.ACTIVE).select_related(
        "occurrence", "created_by"
    )
    for reservation in due:
        end = effective_end(reservation)
        if end <= now:
            with transaction.atomic():
                locked = Reservation.objects.select_for_update(of=("self",)).get(pk=reservation.pk)
                if locked.status != Reservation.ACTIVE:  # pragma: no cover - released meanwhile
                    continue
                _locked_occurrence(locked.occurrence_id)
                end_seats(locked, active_seats(locked), ReservationSeat.EXPIRED, now)
                record(
                    None,
                    "reservation.expired",
                    f"The reservation for {locked.holder_name} ran out",
                    locked,
                )
            emails.notify_reservation_ended(reservation)
            released += 1
        elif reservation.warned_at is None and end - now <= WARNING_BEFORE:
            Reservation.objects.filter(pk=reservation.pk).update(warned_at=now)
            emails.notify_reservation_ending(reservation, end)
            warned += 1
    return {"released": released, "warned": warned}


def reservation_data(reservation: Reservation) -> dict[str, Any]:
    """A reservation for the Reservations screen.

    Args:
        reservation: The reservation to describe.

    Returns:
        A dict with the holder, showing, end time and seats still kept.
    """
    occurrence = reservation.occurrence
    return {
        "id": str(reservation.pk),
        "occurrence_id": str(occurrence.pk),
        "event": occurrence.event.name,
        "starts_at": occurrence.starts_at,
        "holder_name": reservation.holder_name,
        "note": reservation.note,
        "status": reservation.status,
        "ends_at": effective_end(reservation),
        "seat_keys": [s.seat_key for s in active_seats(reservation)],
        "created_by": reservation.created_by.email if reservation.created_by else "",
        "created_at": reservation.created_at,
    }
