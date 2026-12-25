"""Orders, finalising, late payments and expiry."""

from datetime import timedelta
from unittest import mock

import pytest
from django.core import mail
from django.utils import timezone
from kombu.exceptions import OperationalError
from pytest_django import DjangoCaptureOnCommitCallbacks

from tests.booking.helpers import guest, hold_seats, on_sale_occurrence, pending_order
from venue_ticketing.booking import emails, services, tasks
from venue_ticketing.booking.models import Contact, Hold, Order
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.venues.models import Seat

pytestmark = pytest.mark.django_db


def test_an_order_copies_locked_prices_and_extends_the_hold_once() -> None:
    order, token = pending_order(["A1", "B1"])
    assert order.total_minor == 8000
    assert order.currency_code
    assert len(order.reference) == 8
    assert order.link_token_hash == services.hash_token(token)
    assert token not in order.link_token_hash
    assert order.contact is not None
    assert order.contact.email == "buyer@example.com"
    assert order.contact.name == "Bo"
    assert order.hold is not None
    assert order.hold.status == Hold.CONVERTED
    assert order.expires_at == order.hold.expires_at
    assert {i.seat_key: i.price_minor for i in order.items.all()} == {"A1": 5000, "B1": 3000}
    assert order.items.get(seat_key="A1").tier_name == "Front price"


def test_an_order_needs_the_terms() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1"])
    with pytest.raises(services.BookingError) as error:
        services.create_order(guest(), hold.pk, "a@b.co", "", False)
    assert error.value.code == "terms_required"


def test_another_guest_cannot_order_a_hold() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1"], who=1)
    with pytest.raises(services.BookingError) as error:
        services.create_order(guest(2), hold.pk, "a@b.co", "", True)
    assert error.value.code == "not_your_hold"


def test_an_expired_hold_cannot_become_an_order() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1"])
    with pytest.raises(services.BookingError) as error:
        services.create_order(
            guest(), hold.pk, "a@b.co", "", True, now=hold.expires_at + timedelta(seconds=1)
        )
    assert error.value.code == "hold_expired"


def test_a_hold_used_twice_is_refused() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1"])
    services.create_order(guest(), hold.pk, "a@b.co", "", True)
    with pytest.raises(services.BookingError) as error:
        services.create_order(guest(), hold.pk, "a@b.co", "", True)
    assert error.value.code == "hold_expired"


def test_a_seat_taken_out_of_service_stops_the_order() -> None:
    hold = hold_seats(on_sale_occurrence(), ["A1", "A2"])
    Seat.objects.filter(seat_key="A2").update(service_status=Seat.OUT_OF_SERVICE)
    with pytest.raises(services.BookingError) as error:
        services.create_order(guest(), hold.pk, "a@b.co", "", True)
    assert error.value.code == "seat_unavailable"
    assert error.value.seat_keys == ["A2"]


def test_a_paused_date_stops_the_order() -> None:
    occurrence = on_sale_occurrence()
    hold = hold_seats(occurrence, ["A1"])
    catalog.set_paused(occurrence, True)
    with pytest.raises(services.BookingError) as error:
        services.create_order(guest(), hold.pk, "a@b.co", "", True)
    assert error.value.code == "event_not_on_sale"


def test_a_second_order_updates_the_contact_name() -> None:
    occurrence = on_sale_occurrence()
    for name, who in (("Bo", 1), ("Bobby", 2)):
        hold = hold_seats(occurrence, [f"A{who}"], who)
        services.create_order(guest(who), hold.pk, " BUYER@example.com ", name, True)
    assert Contact.objects.count() == 1
    assert Contact.objects.get().name == "Bobby"


def test_finalising_sells_seats_creates_tickets_and_writes_the_event() -> None:
    order, _ = pending_order(["A1", "A2"])
    assert services.finalise_paid_order(order.pk) == services.PAID_NOW
    order.refresh_from_db()
    assert order.status == Order.PAID
    assert order.paid_at is not None
    assert Ticket.objects.filter(order_item__order=order).count() == 2
    sold = OccurrenceSeat.objects.filter(status=OccurrenceSeat.SOLD, order_item_id__isnull=False)
    assert sold.count() == 2
    assert OutboxEvent.objects.filter(type="order.paid").count() == 1


def test_finalising_twice_is_harmless() -> None:
    order, _ = pending_order()
    services.finalise_paid_order(order.pk)
    assert services.finalise_paid_order(order.pk) == services.ALREADY_PAID
    assert Ticket.objects.count() == 2
    assert OutboxEvent.objects.filter(type="order.paid").count() == 1


def test_a_late_payment_still_sells_seats_nobody_else_took() -> None:
    order, _ = pending_order(["A1"])
    late = order.expires_at + timedelta(minutes=30)
    services.expire_orders(late)
    order.refresh_from_db()
    assert order.status == Order.EXPIRED
    assert services.finalise_paid_order(order.pk, late) == services.PAID_NOW


def test_a_late_payment_for_a_seat_someone_else_took_is_not_sold() -> None:
    order, _ = pending_order(["A1"], who=1)
    late = order.expires_at + timedelta(minutes=1)
    services.expire_orders(late)
    other = services.create_hold(guest(2), order.occurrence_id, ["A1"], now=late)
    assert other.status == Hold.ACTIVE
    assert services.finalise_paid_order(order.pk, late) == services.SEATS_GONE
    order.refresh_from_db()
    assert order.status == Order.REFUNDED
    assert not Ticket.objects.exists()
    assert services.finalise_paid_order(order.pk, late) == services.SEATS_GONE


def test_expiry_frees_unpaid_orders_but_not_paid_ones() -> None:
    occurrence = on_sale_occurrence()
    unpaid, _ = pending_order(["A1"], who=1, occurrence=occurrence)
    paid, _ = pending_order(["A2"], who=2, occurrence=occurrence)
    services.finalise_paid_order(paid.pk)
    later = unpaid.expires_at + timedelta(seconds=1)
    assert services.expire_orders(unpaid.expires_at - timedelta(seconds=1)) == 0
    assert services.expire_orders(later) == 1
    unpaid.refresh_from_db()
    paid.refresh_from_db()
    assert unpaid.status == Order.EXPIRED
    assert paid.status == Order.PAID
    assert unpaid.items.get().occurrence_seat.status == OccurrenceSeat.AVAILABLE


def test_paying_sends_the_confirmation_with_the_pdf(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    order, _ = pending_order()
    with django_capture_on_commit_callbacks(execute=True):
        services.finalise_paid_order(order.pk)
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["buyer@example.com"]
    assert message.attachments[0][0].endswith(".pdf")
    assert message.attachments[0][1].startswith(b"%PDF")
    assert order.reference in message.body
    tasks.send_confirmation(str(order.pk))  # running the job again sends nothing more
    assert len(mail.outbox) == 1


def test_a_job_for_a_missing_order_is_ignored() -> None:
    tasks.send_confirmation("0" * 8 + "-0000-0000-0000-" + "0" * 12)
    assert not mail.outbox


def test_a_failing_email_is_retried_and_does_not_undo_the_sale(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    order, _ = pending_order()
    failing = mock.patch.object(emails, "send_confirmation", side_effect=OSError("down"))
    with failing as send, django_capture_on_commit_callbacks(execute=True):
        services.finalise_paid_order(order.pk)
    assert send.call_count == 1 + tasks.send_confirmation.max_retries
    order.refresh_from_db()
    assert order.status == Order.PAID
    assert order.confirmation_sent_at is None


def test_a_queue_that_is_down_does_not_fail_the_payment(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    order, _ = pending_order()
    down = mock.patch.object(
        tasks.send_confirmation, "apply_async", side_effect=OperationalError("down")
    )
    with down, django_capture_on_commit_callbacks(execute=True):
        assert services.finalise_paid_order(order.pk) == services.PAID_NOW
    assert not mail.outbox


def test_the_sweep_sends_confirmations_that_are_overdue() -> None:
    order, _ = pending_order()
    services.finalise_paid_order(order.pk)
    assert tasks.send_missing_confirmations() == 0  # its own job may still be retrying
    Order.objects.filter(pk=order.pk).update(paid_at=timezone.now() - timedelta(hours=1))
    assert tasks.send_missing_confirmations() == 1
    assert len(mail.outbox) == 1
    assert tasks.send_missing_confirmations() == 0


def test_background_tasks_run() -> None:
    assert tasks.expire() == {"orders": 0, "holds": 0, "seat_changes": 0}
    assert tasks.send_missing_confirmations() == 0
