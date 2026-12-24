"""Holds: exclusive, all or nothing, expiring, one per guest."""

import threading
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import connection

from tests.booking.helpers import guest, hold_seats, on_sale_occurrence
from venue_ticketing.booking import services
from venue_ticketing.booking.models import Hold
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.venues.models import Seat

pytestmark = pytest.mark.django_db


def seat(occurrence: Occurrence, key: str) -> OccurrenceSeat:
    return occurrence.seats.get(seat__seat_key=key)


def test_a_hold_reserves_seats_with_locked_prices() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1", "B1"])
    assert hold.status == Hold.ACTIVE
    assert {i.seat_key: i.price_minor for i in hold.items.all()} == {"A1": 5000, "B1": 3000}
    assert seat(occurrence, "A1").status == OccurrenceSeat.HELD


def test_two_buyers_requesting_one_seat_only_one_gets_it() -> None:
    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["A1"], who=1)
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1"], who=2)
    assert error.value.code == "seat_unavailable"
    assert error.value.seat_keys == ["A1"]
    assert error.value.status == 409


def test_a_clash_changes_nothing_and_lists_every_failing_seat() -> None:
    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["A1", "A2"], who=1)
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1", "A2", "B1"], who=2)
    assert error.value.seat_keys == ["A1", "A2"]
    assert seat(occurrence, "B1").status == OccurrenceSeat.AVAILABLE


def test_a_failed_new_hold_keeps_the_guests_old_hold() -> None:
    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["A1"], who=1)
    old = hold_seats(occurrence, ["B1"], who=2)
    with pytest.raises(services.BookingError):
        hold_seats(occurrence, ["A1"], who=2)
    old.refresh_from_db()
    assert old.status == Hold.ACTIVE
    assert seat(occurrence, "B1").status == OccurrenceSeat.HELD


def test_a_new_hold_replaces_the_guests_previous_one() -> None:
    occurrence = on_sale_occurrence()
    first = hold_seats(occurrence, ["A1"])
    second = hold_seats(occurrence, ["A2"])
    first.refresh_from_db()
    assert first.status == Hold.RELEASED
    assert seat(occurrence, "A1").status == OccurrenceSeat.AVAILABLE
    assert services.active_hold(guest()) == second


def test_seats_already_held_cannot_be_held_again_from_another_window() -> None:
    occurrence = on_sale_occurrence()
    first = hold_seats(occurrence, ["A1", "A2"])
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A2", "B1"])
    assert (error.value.code, error.value.seat_keys) == ("already_holding", ["A2"])
    first.refresh_from_db()
    assert first.status == Hold.ACTIVE
    assert seat(occurrence, "B1").status == OccurrenceSeat.AVAILABLE


def test_a_guest_can_choose_the_same_seats_after_giving_them_back() -> None:
    occurrence = on_sale_occurrence()
    first = hold_seats(occurrence, ["A1"])
    services.release_hold(first.pk, guest())
    assert hold_seats(occurrence, ["A1"]).status == Hold.ACTIVE


@pytest.mark.parametrize(
    "status", [OccurrenceSeat.SOLD, OccurrenceSeat.BLOCKED, OccurrenceSeat.RESERVED]
)
def test_a_taken_seat_cannot_be_held(status: str) -> None:
    occurrence = on_sale_occurrence()
    # A sold seat must name its order line; the database insists.
    line = uuid4() if status == OccurrenceSeat.SOLD else None
    OccurrenceSeat.objects.filter(pk=seat(occurrence, "A1").pk).update(
        status=status, order_item_id=line
    )
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1"])
    assert (error.value.code, error.value.seat_keys) == ("seat_unavailable", ["A1"])


def test_an_out_of_service_seat_cannot_be_held() -> None:
    occurrence = on_sale_occurrence()
    Seat.objects.filter(pk=seat(occurrence, "A1").seat_id).update(
        service_status=Seat.OUT_OF_SERVICE
    )
    with pytest.raises(services.BookingError):
        hold_seats(occurrence, ["A1"])


def test_a_seat_waiting_for_payment_cannot_be_held_even_by_the_same_guest() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"])
    services.create_order(guest(), hold.pk, "a@example.com", "", True)
    for who in (1, 2):
        with pytest.raises(services.BookingError) as error:
            hold_seats(occurrence, ["A1"], who=who)
        assert error.value.code == "seat_unavailable"


def test_a_hold_expires_and_the_seat_returns_without_any_job() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"], who=1)
    later = hold.expires_at + timedelta(seconds=1)
    assert services.active_hold(guest(1), later) is None
    assert catalog.availability_string(occurrence, later).startswith("A")
    new = services.create_hold(guest(2), occurrence.pk, ["A1"], now=later)
    assert new.status == Hold.ACTIVE
    hold.refresh_from_db()
    assert hold.status == Hold.EXPIRED


def test_the_tidy_up_job_frees_lapsed_holds() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"])
    assert services.expire_holds(hold.expires_at - timedelta(seconds=1)) == 0
    assert services.expire_holds(hold.expires_at + timedelta(seconds=1)) == 1
    assert seat(occurrence, "A1").status == OccurrenceSeat.AVAILABLE
    assert services.expire_holds(hold.expires_at + timedelta(seconds=1)) == 0


def test_seat_limit_is_per_tenant_setting() -> None:
    occurrence = on_sale_occurrence()
    settings = TenantSettings.load()
    settings.max_seats_per_hold = 2
    settings.save()
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1", "A2", "A3"])
    assert error.value.code == "too_many_seats"


def test_duplicate_or_empty_seat_lists_are_refused() -> None:
    occurrence = on_sale_occurrence()
    with pytest.raises(services.BookingError) as dup:
        hold_seats(occurrence, ["A1", "A1"])
    assert dup.value.code == "duplicate_seats"
    with pytest.raises(services.BookingError) as none:
        hold_seats(occurrence, [])
    assert none.value.code == "no_seats"


def test_unknown_seats_are_reported() -> None:
    occurrence = on_sale_occurrence()
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["Z9"])
    assert error.value.seat_keys == ["Z9"]


def test_blocked_and_out_of_service_seats_are_refused() -> None:
    occurrence = on_sale_occurrence()
    occurrence.seats.filter(seat__seat_key="A1").update(status=OccurrenceSeat.BLOCKED)
    Seat.objects.filter(seat_key="A2").update(service_status=Seat.OUT_OF_SERVICE)
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1", "A2", "A3"])
    assert error.value.seat_keys == ["A1", "A2"]


def test_a_date_that_is_not_on_sale_cannot_be_held() -> None:
    occurrence = on_sale_occurrence()
    catalog.set_paused(occurrence, True)
    with pytest.raises(services.BookingError) as error:
        hold_seats(occurrence, ["A1"])
    assert error.value.code == "event_not_on_sale"
    with pytest.raises(services.BookingError):
        services.create_hold(guest(), guest(99), ["A1"])


def test_releasing_a_hold_returns_the_seats() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"])
    services.release_hold(hold.pk, guest())
    assert seat(occurrence, "A1").status == OccurrenceSeat.AVAILABLE
    services.release_hold(hold.pk, guest())  # again: harmless


def test_another_guest_cannot_release_a_hold() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1"])
    with pytest.raises(services.BookingError) as error:
        services.release_hold(hold.pk, guest(2))
    assert error.value.status == 403


def test_the_database_allows_one_active_hold_per_guest() -> None:
    from django.db import IntegrityError, transaction

    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["A1"])
    with pytest.raises(IntegrityError), transaction.atomic():
        Hold.objects.create(
            guest_id=guest(),
            occurrence=occurrence,
            expires_at=occurrence.starts_at,
        )


def test_quote_prices_without_saving() -> None:
    occurrence = on_sale_occurrence()
    quote = services.quote(occurrence, ["A1", "B1"])
    assert quote.total_minor == 8000
    assert not Hold.objects.exists()
    with pytest.raises(services.BookingError):
        services.quote(occurrence, ["A1", "A1"])
    with pytest.raises(services.BookingError):
        services.quote(occurrence, ["Q1"])


@pytest.mark.django_db(transaction=True)
def test_simultaneous_requests_for_one_seat_give_it_to_exactly_one() -> None:
    occurrence = on_sale_occurrence()
    results: list[str] = []

    def attempt(who: int) -> None:
        try:
            hold_seats(occurrence, ["A1"], who=who)
            results.append("won")
        except services.BookingError:
            results.append("lost")
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(1, 6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["lost"] * 4 + ["won"]
