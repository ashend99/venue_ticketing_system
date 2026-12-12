"""Reservations: keeping seats for a named person, releasing them, and running out."""

from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail

from tests.accounts.factories import make_user
from tests.booking.helpers import guest, hold_seats, on_sale_occurrence
from tests.catalog.helpers import NOW, make_event, make_layout, make_occurrence
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import reservations, services, tasks
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import OccurrenceSeat, Reservation, ReservationSeat

pytestmark = pytest.mark.django_db


def later(occurrence, days: float = 2):  # type: ignore[no-untyped-def]
    return datetime.now(UTC) + timedelta(days=days)


def reserve(occurrence, keys=("A1", "A2"), user=None, **kwargs):  # type: ignore[no-untyped-def]
    return reservations.reserve(
        user or make_user("manager"),
        occurrence.pk,
        list(keys),
        kwargs.pop("holder", "VIP Guest"),
        kwargs.pop("ends_at", later(occurrence)),
        **kwargs,
    )


def seat_status(occurrence, key: str) -> str:  # type: ignore[no-untyped-def]
    return occurrence.seats.get(seat__seat_key=key).status


def test_reserving_marks_seats_and_hides_the_reason_from_buyers() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserve(occurrence, note=" for the sponsor ")
    assert seat_status(occurrence, "A1") == OccurrenceSeat.RESERVED
    assert reservation.note == "for the sponsor"
    assert catalog.availability_string(occurrence).startswith("BB")
    assert catalog.availability_string(occurrence, staff=True).startswith("RR")
    assert AuditEntry.objects.filter(action="reservation.created").exists()


def test_a_reserved_seat_cannot_be_held_or_bought_on_the_website() -> None:
    occurrence = on_sale_occurrence()
    reserve(occurrence)
    with pytest.raises(BookingError) as error:
        hold_seats(occurrence, ["A1"])
    assert error.value.code == "seat_unavailable"


def test_two_staff_cannot_reserve_one_seat() -> None:
    occurrence = on_sale_occurrence()
    reserve(occurrence, ["A1"], make_user("manager"))
    with pytest.raises(BookingError) as error:
        reserve(occurrence, ["A1", "A3"], make_user("owner"))
    assert error.value.seat_keys == ["A1"]
    assert Reservation.objects.count() == 1


def test_a_seat_held_by_a_buyer_cannot_be_reserved() -> None:
    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["A1"])
    with pytest.raises(BookingError):
        reserve(occurrence, ["A1"])


def test_a_lapsed_hold_does_not_block_a_reservation() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"])
    OccurrenceSeat.objects.filter(hold_id=hold.pk).update(
        held_until=datetime.now(UTC) - timedelta(minutes=1)
    )
    reserve(occurrence, ["A1"])
    hold.refresh_from_db()
    assert hold.status == "expired"
    assert seat_status(occurrence, "A1") == OccurrenceSeat.RESERVED


@pytest.mark.parametrize(
    ("keys", "holder", "code"),
    [
        (["A1"], " ", "holder_required"),
        ([], "VIP", "no_seats"),
        (["A1", "A1"], "VIP", "duplicate_seats"),
        (["ZZ"], "VIP", "seat_unavailable"),
    ],
)
def test_bad_reservations_are_refused(keys: list[str], holder: str, code: str) -> None:
    occurrence = on_sale_occurrence()
    with pytest.raises(BookingError) as error:
        reserve(occurrence, keys, holder=holder)
    assert error.value.code == code


def test_a_reservation_cannot_outlast_sales_closing() -> None:
    occurrence = on_sale_occurrence()
    with pytest.raises(BookingError) as error:
        reserve(occurrence, ends_at=occurrence.sales_close_at + timedelta(hours=1))
    assert error.value.code == "reservation_too_long"
    with pytest.raises(BookingError) as error:
        reserve(occurrence, ends_at=datetime.now(UTC) - timedelta(hours=1))
    assert error.value.code == "reservation_ends_early"


def test_a_reservation_ends_when_sales_close_if_that_comes_first() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserve(occurrence)
    # The sales closing time moves earlier than the reservation's own end date.
    type(occurrence).objects.filter(pk=occurrence.pk).update(
        sales_close_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    reservation.refresh_from_db()
    assert reservations.effective_end(reservation) < reservation.ends_at
    result = reservations.expire_due()
    assert result["released"] == 1
    assert seat_status(occurrence, "A1") == OccurrenceSeat.AVAILABLE


def test_a_reservation_cannot_be_made_on_a_stopped_showing() -> None:
    occurrence = on_sale_occurrence()
    type(occurrence).objects.filter(pk=occurrence.pk).update(status="cancelled")
    with pytest.raises(BookingError) as error:
        reserve(occurrence)
    assert error.value.code == "showing_not_open"


def test_a_missing_showing_is_a_404() -> None:
    import uuid

    with pytest.raises(BookingError) as error:
        reservations.reserve(None, uuid.uuid4(), ["A1"], "VIP", datetime.now(UTC))
    assert error.value.status == 404
    with pytest.raises(BookingError):
        reservations.seat_range(uuid.uuid4(), "A1", "A2")


def test_seats_reserved_before_publishing_exist_as_reserved_after_it() -> None:
    now = datetime.now(UTC)
    event = make_event(make_layout(name="pre"))
    draft = make_occurrence(
        event, start=now + timedelta(days=10), public_sales_open_at=now - timedelta(days=1)
    )
    reservation = reserve(draft, ["A1", "B2"], ends_at=now + timedelta(days=3))
    assert not draft.seats.exists()
    published = catalog.publish_occurrence(draft, now=now)
    assert seat_status(published, "A1") == OccurrenceSeat.RESERVED
    assert seat_status(published, "B2") == OccurrenceSeat.RESERVED
    assert seat_status(published, "A2") == OccurrenceSeat.AVAILABLE
    assert published.seats.get(seat__seat_key="A1").reservation_id == reservation.pk
    # Their seat numbers are the same: the unreserved seats stay on sale.
    assert catalog.availability_string(published).count("B") == 2
    _ = NOW


def test_seat_range_follows_the_layout_order() -> None:
    occurrence = on_sale_occurrence()
    assert reservations.seat_range(occurrence.pk, "A1", "A3") == ["A1", "A2", "A3"]
    assert reservations.seat_range(occurrence.pk, "A3", "A2") == ["A2", "A3"]
    with pytest.raises(BookingError):
        reservations.seat_range(occurrence.pk, "A1", "Q9")


def test_releasing_some_then_the_rest() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserve(occurrence, ["A1", "A2", "A3"])
    staff = make_user("manager")
    reservations.release(staff, reservation.pk, ["A1"])
    assert seat_status(occurrence, "A1") == OccurrenceSeat.AVAILABLE
    assert seat_status(occurrence, "A2") == OccurrenceSeat.RESERVED
    reservation.refresh_from_db()
    assert reservation.status == Reservation.ACTIVE
    with pytest.raises(BookingError):
        reservations.release(staff, reservation.pk, ["A1"])
    reservations.release(staff, reservation.pk)
    reservation.refresh_from_db()
    assert reservation.status == Reservation.RELEASED
    assert reservation.ended_at is not None
    with pytest.raises(BookingError) as error:
        reservations.release(staff, reservation.pk)
    assert error.value.code == "reservation_not_active"
    # The seats can be reserved again once released.
    reserve(occurrence, ["A1"])


def test_an_unknown_reservation_is_a_404() -> None:
    import uuid

    with pytest.raises(BookingError) as error:
        reservations.release(None, uuid.uuid4())
    assert error.value.status == 404


def test_the_job_warns_a_day_ahead_once_then_releases() -> None:
    occurrence = on_sale_occurrence()
    staff = make_user("manager")
    now = datetime.now(UTC)
    reservation = reserve(occurrence, user=staff, ends_at=now + timedelta(hours=20))
    mail.outbox.clear()
    assert tasks.expire_reservations() == {"released": 0, "warned": 1}
    assert len(mail.outbox) == 1
    assert "ends soon" in mail.outbox[0].subject
    assert tasks.expire_reservations() == {"released": 0, "warned": 0}
    assert len(mail.outbox) == 1
    result = reservations.expire_due(now + timedelta(hours=21))
    assert result == {"released": 1, "warned": 0}
    reservation.refresh_from_db()
    assert reservation.status == Reservation.EXPIRED
    assert seat_status(occurrence, "A1") == OccurrenceSeat.AVAILABLE
    assert "released" in mail.outbox[-1].subject
    assert AuditEntry.objects.filter(action="reservation.expired").exists()


def test_a_reservation_far_from_ending_is_left_alone() -> None:
    occurrence = on_sale_occurrence()
    reserve(occurrence, ends_at=datetime.now(UTC) + timedelta(days=5))
    assert reservations.expire_due() == {"released": 0, "warned": 0}


def test_no_email_is_sent_when_nobody_made_the_reservation() -> None:
    occurrence = on_sale_occurrence()
    reservations.reserve(None, occurrence.pk, ["A1"], "VIP", datetime.now(UTC) + timedelta(hours=5))
    mail.outbox.clear()
    reservations.expire_due()
    reservations.expire_due(datetime.now(UTC) + timedelta(days=1))
    assert mail.outbox == []


def test_stopping_a_showing_releases_its_reservations() -> None:
    from venue_ticketing.booking import showings

    occurrence = on_sale_occurrence()
    reservation = reserve(occurrence)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"), "weather")
    reservation.refresh_from_db()
    assert reservation.status == Reservation.RELEASED
    assert services.BookingError is BookingError
    assert guest(1)
    assert ReservationSeat.objects.filter(ended_at__isnull=True).count() == 0
