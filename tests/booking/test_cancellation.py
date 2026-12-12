"""Cancelling tickets: separate from refunds, and safe to repeat."""

from datetime import UTC, datetime

import pytest

from tests.accounts.factories import make_user
from tests.booking.helpers import guest, on_sale_occurrence, paid_online, paid_order
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import cancellation, corrections, services
from venue_ticketing.booking.models import Order, SeatChange
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.venues.models import Seat

pytestmark = pytest.mark.django_db


def cancel(order: Order, keys: list[str] | None = None, cause: str = "staff") -> list:
    return cancellation.cancel_items(order.pk, keys or [], make_user("manager"), cause, "because")


def test_a_partial_cancellation_voids_only_the_chosen_tickets() -> None:
    order, _ = paid_order(["A1", "A2", "A3"])
    items = cancel(order, ["A2"])
    assert [i.seat_key for i in items] == ["A2"]
    order.refresh_from_db()
    assert order.status == Order.PAID
    statuses = {t.seat_key: t.status for t in Ticket.objects.filter(order_item__order=order)}
    assert statuses == {"A1": "valid", "A2": "void", "A3": "valid"}
    seat = OccurrenceSeat.objects.get(occurrence=order.occurrence, seat__seat_key="A2")
    assert seat.status == OccurrenceSeat.AVAILABLE
    assert seat.order_item_id is None
    kept = OccurrenceSeat.objects.get(occurrence=order.occurrence, seat__seat_key="A1")
    assert kept.status == OccurrenceSeat.SOLD
    assert OutboxEvent.objects.filter(type="order.cancelled").count() == 1


def test_cancelling_everything_marks_the_order_cancelled() -> None:
    order, _ = paid_order(["A1", "A2"])
    cancel(order)
    order.refresh_from_db()
    assert order.status == Order.CANCELLED
    assert AuditEntry.objects.filter(action="order.cancelled").count() == 1
    item = order.items.first()
    assert item is not None
    assert item.is_cancelled
    assert item.cancel_cause == "staff"


def test_pressing_cancel_twice_cancels_once() -> None:
    order, _ = paid_order(["A1"])
    cancel(order)
    with pytest.raises(BookingError) as error:
        cancel(order)
    assert error.value.code == "already_cancelled"
    assert AuditEntry.objects.filter(action="order.cancelled").count() == 1


def test_an_unknown_seat_changes_nothing() -> None:
    order, _ = paid_order(["A1", "A2"])
    with pytest.raises(BookingError) as error:
        cancel(order, ["A1", "C9"])
    assert error.value.code == "seat_not_in_order"
    assert error.value.seat_keys == ["C9"]
    assert Ticket.objects.filter(order_item__order=order, status="valid").count() == 2


def test_an_unpaid_order_cannot_be_cancelled() -> None:
    from tests.booking.helpers import pending_order

    order, _ = pending_order()
    with pytest.raises(BookingError) as error:
        cancel(order)
    assert error.value.code == "order_not_paid"


def test_cancelling_never_moves_money() -> None:
    order, payment = paid_online(["A1", "A2"])
    cancel(order)
    payment.refresh_from_db()
    assert payment.status == Payment.SUCCEEDED
    assert Refund.objects.count() == 0


def test_a_seat_out_of_service_stays_unsellable_after_cancelling() -> None:
    order, _ = paid_order(["A1"])
    Seat.objects.filter(seat_key="A1", layout=order.occurrence.layout).update(
        service_status=Seat.OUT_OF_SERVICE
    )
    cancel(order)
    with pytest.raises(BookingError) as error:
        services.create_hold(guest(2), order.occurrence_id, ["A1"])
    assert error.value.code == "seat_unavailable"


def test_a_used_ticket_stays_used() -> None:
    order, _ = paid_order(["A1", "A2"])
    Ticket.objects.filter(order_item__order=order, seat_key="A1").update(status=Ticket.USED)
    assert cancellation.has_used_ticket(order)
    cancel(order)
    assert Ticket.objects.get(seat_key="A1", order_item__order=order).status == Ticket.USED
    assert Ticket.objects.get(seat_key="A2", order_item__order=order).status == Ticket.VOID
    assert not cancellation.has_used_ticket(order)


def test_a_cancelled_seat_can_be_sold_again() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1"], who=1, occurrence=occurrence)
    cancel(order)
    other, _ = paid_order(["A1"], who=2, occurrence=occurrence)
    assert other.status == Order.PAID
    assert Ticket.objects.filter(order_item__order=other, status="valid").count() == 1


def test_cancelling_a_seat_ends_a_change_waiting_for_payment() -> None:
    tenant = TenantSettings.load()
    tenant.price_difference_mode = "link"
    tenant.save()
    order, _ = paid_order(["B1"])
    change = corrections.start_seat_change(order.pk, "B1", "A1", make_user("manager"), "link")
    held = OccurrenceSeat.objects.get(occurrence=order.occurrence, seat__seat_key="A1")
    assert held.status == OccurrenceSeat.HELD
    cancel(order)
    change.refresh_from_db()
    held.refresh_from_db()
    assert change.status == SeatChange.EXPIRED
    assert held.status == OccurrenceSeat.AVAILABLE


def test_corrections_ignore_cancelled_seats() -> None:
    order, _ = paid_order(["A1", "A2"])
    cancel(order, ["A1"])
    with pytest.raises(BookingError) as error:
        corrections.start_seat_change(order.pk, "A1", "A3", make_user("manager"))
    assert error.value.code == "seat_not_in_order"
    corrections.correct_email(order.pk, "new@example.com", make_user("manager"))
    tickets = Ticket.objects.filter(order_item__order=order, status="valid")
    assert [t.seat_key for t in tickets] == ["A2"]


def test_a_payment_after_the_showing_was_cancelled_sells_nothing() -> None:
    from tests.booking.helpers import pending_order
    from venue_ticketing.catalog.models import Occurrence

    order, _ = pending_order(["A1"])
    Occurrence.objects.filter(pk=order.occurrence_id).update(status=Occurrence.CANCELLED)
    assert services.finalise_paid_order(order.pk, datetime.now(UTC)) == services.SEATS_GONE
    order.refresh_from_db()
    assert order.status == Order.REFUNDED
