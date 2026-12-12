"""Desk and phone sales, free tickets, converting reservations, and printed tickets."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tests.accounts.factories import make_user
from tests.booking.helpers import hold_seats, on_sale_occurrence
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import desk, reservations
from venue_ticketing.booking.models import Hold, Order
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog.models import OccurrenceSeat, Reservation
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import services as payments
from venue_ticketing.payments.models import Payment
from venue_ticketing.tickets.models import Ticket

pytestmark = pytest.mark.django_db


def staff_hold(user, occurrence, keys=("A1", "A2")):  # type: ignore[no-untyped-def]
    return desk.staff_hold(user, occurrence.pk, list(keys))


def sell(user, occurrence, keys=("A1", "A2"), **kwargs):  # type: ignore[no-untyped-def]
    hold = staff_hold(user, occurrence, keys)
    kwargs.setdefault("method", desk.CASH)
    return desk.complete_sale(user, hold.pk, **kwargs)


def test_a_desk_sale_without_email_prints_tickets_that_scan() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    sale = sell(user, occurrence)
    order = sale.order
    assert sale.state == "paid"
    assert order.status == Order.PAID
    assert order.channel == Order.DESK
    assert order.contact is None
    assert order.created_by == user
    tickets = Ticket.objects.filter(order_item__order=order)
    assert tickets.count() == 2
    assert all(t.token and t.status == Ticket.VALID for t in tickets)
    printed = desk.print_tickets(user, order.pk)
    assert printed["reprint"] is False
    assert printed["paper_size"] == "a4"
    assert {t["seat_key"] for t in printed["tickets"]} == {"A1", "A2"}


def test_the_desk_payment_is_recorded_once() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    sale = sell(user, occurrence, method=desk.CARD_MACHINE, reference=" slip 77 ")
    payment = Payment.objects.get(order=sale.order)
    assert (payment.method, payment.reference, payment.staff) == ("card_machine", "slip 77", user)
    assert payment.status == Payment.SUCCEEDED
    assert payment.amount_minor == sale.order.total_minor
    # Recording again finds the same payment instead of making a second one.
    again = payments.record_desk_payment(sale.order, "card_machine", "slip 77", user)
    assert again.pk == payment.pk
    assert Payment.objects.filter(order=sale.order).count() == 1


def test_a_staff_hold_uses_the_staff_limits() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    settings = TenantSettings.load()
    settings.staff_hold_max_seats = 2
    settings.staff_hold_minutes = 30
    settings.save()
    hold = staff_hold(user, occurrence, ["A1", "A2"])
    assert hold.guest_id == user.pk
    assert hold.expires_at - datetime.now(UTC) > timedelta(minutes=25)
    with pytest.raises(BookingError):
        staff_hold(user, occurrence, ["A1", "A2", "A3"])


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"method": "bitcoin"}, "method_invalid"),
        ({"method": desk.CASH, "channel": "website"}, "channel_invalid"),
        ({"method": desk.CARD_MACHINE}, "reference_required"),
        ({"method": desk.FREE, "name": "Pat"}, "reason_required"),
    ],
)
def test_a_sale_with_missing_details_is_refused(kwargs: dict[str, str], code: str) -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    with pytest.raises(BookingError) as error:
        sell(user, occurrence, **kwargs)
    assert error.value.code == code
    assert not Order.objects.exists()


def test_someone_elses_hold_cannot_be_sold() -> None:
    occurrence = on_sale_occurrence()
    hold = staff_hold(make_user("box_office"), occurrence)
    with pytest.raises(BookingError) as error:
        desk.complete_sale(make_user("box_office"), hold.pk, method=desk.CASH)
    assert error.value.status == 403


def test_a_phone_sale_with_an_email_keeps_the_contact() -> None:
    occurrence = on_sale_occurrence()
    sale = sell(
        make_user("box_office"),
        occurrence,
        channel=Order.PHONE,
        email="Caller@Example.com",
        name="Caller",
    )
    assert sale.order.channel == Order.PHONE
    assert sale.order.contact is not None
    assert sale.order.contact.email == "caller@example.com"


def test_a_different_price_needs_a_reason_and_is_audited() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("manager")
    hold = staff_hold(user, occurrence)
    with pytest.raises(BookingError) as error:
        desk.complete_sale(user, hold.pk, method=desk.CASH, prices={"A1": 1000})
    assert error.value.code == "reason_required"
    for prices, code in (({"Z9": 1}, "seat_unavailable"), ({"A1": -5}, "price_invalid")):
        with pytest.raises(BookingError) as error:
            desk.complete_sale(user, hold.pk, method=desk.CASH, prices=prices, reason="x")
        assert error.value.code == code
    sale = desk.complete_sale(
        user, hold.pk, method=desk.CASH, prices={"A1": 1000}, reason="Friend of the owner"
    )
    assert sale.order.total_minor == 1000 + 5000
    assert sale.order.reason == "Friend of the owner"
    assert AuditEntry.objects.filter(action="order.discount").exists()


def test_free_tickets_need_no_payment_and_are_audited() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("manager")
    sale = sell(user, occurrence, method=desk.FREE, name="Press Pat", reason="Press pass")
    assert sale.order.channel == Order.FREE
    assert sale.order.total_minor == 0
    assert sale.order.status == Order.PAID
    assert not Payment.objects.filter(order=sale.order).exists()
    assert AuditEntry.objects.filter(action="order.complimentary").exists()
    assert Ticket.objects.filter(order_item__order=sale.order).count() == 2


def test_a_payment_link_sale_stays_unpaid_until_the_buyer_pays() -> None:
    occurrence = on_sale_occurrence()
    sale = sell(make_user("box_office"), occurrence, method=desk.LINK, email="b@example.com")
    assert sale.state == "link_pending"
    assert sale.order.status == Order.PENDING
    assert not Payment.objects.filter(order=sale.order).exists()


# ---- reservations -------------------------------------------------------------------------------


def reserved(occurrence, keys=("A1", "A2")):  # type: ignore[no-untyped-def]
    return reservations.reserve(
        make_user("manager"),
        occurrence.pk,
        list(keys),
        "Sponsor",
        datetime.now(UTC) + timedelta(days=2),
    )


def test_converting_a_reservation_makes_one_order_and_twice_gives_one() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("manager")
    reservation = reserved(occurrence)
    sale = desk.convert_reservation(user, reservation.pk, method=desk.CASH)
    assert sale.order.channel == Order.RESERVATION
    assert sale.order.holder_name == "Sponsor"
    assert sale.order.status == Order.PAID
    reservation.refresh_from_db()
    assert reservation.status == Reservation.CONVERTED
    assert {s.status for s in occurrence.seats.filter(seat__seat_key__in=["A1", "A2"])} == {
        OccurrenceSeat.SOLD
    }
    with pytest.raises(BookingError) as error:
        desk.convert_reservation(user, reservation.pk, method=desk.CASH)
    assert error.value.status == 409
    assert Order.objects.count() == 1
    assert Payment.objects.count() == 1
    assert Ticket.objects.count() == 2
    assert Hold.objects.filter(status=Hold.ACTIVE).count() == 0
    assert AuditEntry.objects.filter(action="reservation.converted").exists()


def test_converting_some_seats_leaves_the_rest_reserved() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserved(occurrence, ["A1", "A2", "A3"])
    user = make_user("manager")
    desk.convert_reservation(user, reservation.pk, method=desk.FREE, seat_keys=["A1"], reason="vip")
    reservation.refresh_from_db()
    assert reservation.status == Reservation.ACTIVE
    assert [s.seat_key for s in reservations.active_seats(reservation)] == ["A2", "A3"]
    with pytest.raises(BookingError):
        desk.convert_reservation(user, reservation.pk, method=desk.CASH, seat_keys=["A1"])
    sale = desk.convert_reservation(
        user, reservation.pk, method=desk.CASH, name="Alt Name", email="a@example.com"
    )
    assert sale.order.holder_name == "Alt Name"
    reservation.refresh_from_db()
    assert reservation.status == Reservation.CONVERTED


def test_converting_on_a_draft_or_closed_showing_is_refused() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("manager")
    reservation = reserved(occurrence)
    type(occurrence).objects.filter(pk=occurrence.pk).update(status="draft")
    with pytest.raises(BookingError) as error:
        desk.convert_reservation(user, reservation.pk, method=desk.CASH)
    assert error.value.code == "not_published"
    type(occurrence).objects.filter(pk=occurrence.pk).update(
        status="published", sales_close_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    with pytest.raises(BookingError) as error:
        desk.convert_reservation(user, reservation.pk, method=desk.CASH)
    assert error.value.code == "event_not_on_sale"


def test_converting_needs_valid_payment_details() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserved(occurrence)
    with pytest.raises(BookingError) as error:
        desk.convert_reservation(make_user("manager"), reservation.pk, method=desk.CARD_MACHINE)
    assert error.value.code == "reference_required"


def test_converting_nothing_is_refused() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserved(occurrence)
    user = make_user("manager")
    with pytest.raises(BookingError):
        desk.convert_reservation(user, reservation.pk, method=desk.CASH, seat_keys=["B3"])
    with pytest.raises(BookingError):
        desk.convert_reservation(user, uuid.uuid4(), method=desk.CASH)


def test_the_conversion_price_can_change() -> None:
    occurrence = on_sale_occurrence()
    reservation = reserved(occurrence, ["A1"])
    sale = desk.convert_reservation(
        make_user("manager"),
        reservation.pk,
        method=desk.CASH,
        prices={"A1": 100},
        reason="sponsor deal",
    )
    assert sale.order.total_minor == 100


# ---- printing ----------------------------------------------------------------------------------


def test_reprinting_is_allowed_and_counted() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    order = sell(user, occurrence).order
    first = desk.print_tickets(user, order.pk)
    second = desk.print_tickets(user, order.pk)
    assert (first["reprint"], second["reprint"]) == (False, True)
    assert {t["print_count"] for t in second["tickets"]} == {2}
    assert set(Ticket.objects.values_list("print_count", flat=True)) == {2}
    assert AuditEntry.objects.filter(action="ticket.reprinted").exists()


def test_reissuing_voids_the_old_codes_and_prints_new_ones() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    order = sell(user, occurrence).order
    old = set(Ticket.objects.values_list("token", flat=True))
    result = desk.print_tickets(user, order.pk, reissue=True)
    assert result["reissued"] is True
    valid = set(Ticket.objects.filter(status=Ticket.VALID).values_list("token", flat=True))
    assert valid and not (valid & old)
    assert AuditEntry.objects.filter(action="ticket.reissued").exists()


def test_printing_needs_a_paid_order_with_tickets() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    pending = sell(user, occurrence, method=desk.LINK).order
    with pytest.raises(BookingError) as error:
        desk.print_tickets(user, pending.pk)
    assert error.value.code == "order_not_paid"
    with pytest.raises(BookingError) as error:
        desk.print_tickets(user, uuid.uuid4())
    assert error.value.status == 404
    paid = sell(user, occurrence, ["B1"]).order
    Ticket.objects.filter(order_item__order=paid).update(status=Ticket.VOID)
    with pytest.raises(BookingError) as error:
        desk.print_tickets(user, paid.pk)
    assert error.value.code == "nothing_to_print"


def test_a_website_hold_is_unaffected_by_staff_holds() -> None:
    occurrence = on_sale_occurrence()
    hold_seats(occurrence, ["B1"])
    sell(make_user("box_office"), occurrence, ["A1"])
