"""Refunds: every route, exact amounts, never twice, never more than paid."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.core import mail

from tests.accounts.factories import make_user
from tests.booking.helpers import guest, on_sale_occurrence, paid_online
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import corrections, services
from venue_ticketing.booking.services import BookingError
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.payments import refunds, services as payments, tasks
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.payments.providers import FakeProvider, get_provider

pytestmark = pytest.mark.django_db


def fake() -> FakeProvider:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    return provider


@pytest.fixture(autouse=True)
def reset_fake() -> None:
    fake().fail_refund = False
    fake().fail_checkout = False
    fake().refunds_made = {}
    fake().refund_calls_paid = 0


def test_a_refund_with_no_route_is_refused() -> None:
    order, _ = paid_online()
    for route in ("", "because", "automatic"):
        with pytest.raises(BookingError) as error:
            refunds.create_refunds(order.pk, 100, route)
        assert error.value.code == "refund_route_required"
    assert Refund.objects.count() == 0


def test_a_refund_must_be_more_than_zero() -> None:
    order, _ = paid_online()
    with pytest.raises(BookingError) as error:
        refunds.create_refunds(order.pk, 0, Refund.STAFF)
    assert error.value.code == "refund_amount_invalid"


@pytest.mark.parametrize(
    "route",
    [Refund.PURCHASE_ERROR, Refund.STAFF, Refund.POSTPONEMENT_OFFER, Refund.SITE_POLICY],
)
def test_each_route_saves_then_sends_a_refund(route: str) -> None:
    order, payment = paid_online(["A1"])
    mail.outbox.clear()
    made = refunds.create_refunds(order.pk, 5000, route, make_user("owner"), "reason")
    assert [r.route for r in made] == [route]
    assert made[0].status == Refund.PENDING  # saved before the provider is called
    assert refunds.process_all(made) == [Refund.SUCCEEDED]
    made[0].refresh_from_db()
    payment.refresh_from_db()
    assert made[0].provider_reference
    assert payment.status == Payment.REFUNDED
    assert payment.refund_reference == made[0].provider_reference
    assert len(mail.outbox) == 1
    assert OutboxEvent.objects.filter(type="order.refunded").count() == 1


def test_a_partial_refund_leaves_the_payment_open_to_more() -> None:
    order, payment = paid_online(["A1", "A2"])  # 10000
    refunds.process_all(refunds.create_refunds(order.pk, 3333, Refund.STAFF))
    payment.refresh_from_db()
    assert payment.status == Payment.SUCCEEDED
    assert refunds.refundable_left(order.pk) == 10000 - 3333
    refunds.process_all(refunds.create_refunds(order.pk, 6667, Refund.STAFF))
    payment.refresh_from_db()
    assert payment.status == Payment.REFUNDED
    assert refunds.refundable_left(order.pk) == 0


def test_refunds_never_add_up_to_more_than_was_paid() -> None:
    order, _ = paid_online(["A1"])  # 5000
    refunds.create_refunds(order.pk, 3000, Refund.STAFF)
    with pytest.raises(BookingError) as error:
        refunds.create_refunds(order.pk, 2001, Refund.STAFF)
    assert error.value.code == "refund_exceeds_paid"
    refunds.create_refunds(order.pk, 2000, Refund.STAFF)
    assert sum(r.amount_minor for r in Refund.objects.all()) == 5000


def test_a_double_click_pays_once() -> None:
    order, _ = paid_online(["A1"])
    (refund,) = refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    assert refunds.process_refund(refund.pk) == Refund.SUCCEEDED
    assert refunds.process_refund(refund.pk) == Refund.SUCCEEDED
    assert fake().refund_calls_paid == 1
    # The provider also answers a repeat of the same key with the same refund.
    key = str(refund.pk)
    assert fake().refund("session", 1, key) == fake().refund("session", 1, key)
    assert fake().refund_calls_paid == 1


def test_money_going_back_is_written_to_the_audit_log_once() -> None:
    order, _ = paid_online()
    refund = refunds.create_refunds(order.pk, 1000, Refund.STAFF)[0]
    refunds.process_refund(refund.pk)
    refunds.process_refund(refund.pk)
    entry = AuditEntry.objects.get(action="refund.succeeded")
    amount = TenantSettings.load().format_amount(1000)
    assert entry.summary == f"Order {order.reference}: {amount} returned to the buyer"


def test_an_unknown_refund_is_reported_busy() -> None:
    assert refunds.process_refund(uuid4()) == refunds.BUSY


def test_a_failed_refund_retries_then_reaches_the_staff_queue() -> None:
    order, payment = paid_online(["A1"])
    (refund,) = refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    fake().fail_refund = True
    assert refunds.process_refund(refund.pk) == Refund.FAILED
    assert refunds.process_refund(refund.pk) == Refund.FAILED
    assert refunds.process_refund(refund.pk) == Refund.NEEDS_STAFF
    refund.refresh_from_db()
    assert refund.attempts == 3
    assert refund.last_error
    assert [r.pk for r in refunds.queue()] == [refund.pk]
    payment.refresh_from_db()
    assert payment.status == Payment.SUCCEEDED
    # A stuck refund still counts: it is owed, so it cannot be refunded a second time.
    assert refunds.refundable_left(order.pk) == 0


def test_the_background_job_retries_failed_refunds() -> None:
    order, _ = paid_online(["A1"])
    (refund,) = refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    fake().fail_refund = True
    assert tasks.retry_refunds() == 1
    refund.refresh_from_db()
    assert refund.status == Refund.FAILED
    fake().fail_refund = False
    assert refunds.retry_due() == 1
    refund.refresh_from_db()
    assert refund.status == Refund.SUCCEEDED
    assert refunds.retry_due() == 0


def test_staff_can_retry_a_stuck_refund() -> None:
    order, _ = paid_online(["A1"])
    (refund,) = refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    fake().fail_refund = True
    for _ in range(3):
        refunds.process_refund(refund.pk)
    fake().fail_refund = False
    assert refunds.retry_by_staff(refund.pk, make_user("owner")) == Refund.SUCCEEDED
    assert AuditEntry.objects.filter(action="refund.retried").count() == 1
    with pytest.raises(BookingError) as error:
        refunds.retry_by_staff(refund.pk, make_user("owner"))
    assert error.value.code == "refund_not_stuck"


def test_staff_can_mark_a_refund_as_paid_by_hand() -> None:
    order, payment = paid_online(["A1"])
    (refund,) = refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    fake().fail_refund = True
    for _ in range(3):
        refunds.process_refund(refund.pk)
    owner = make_user("owner")
    with pytest.raises(BookingError) as error:
        refunds.mark_done_by_hand(refund.pk, "  ", owner)
    assert error.value.code == "reference_required"
    done = refunds.mark_done_by_hand(refund.pk, "bank transfer 42", owner)
    payment.refresh_from_db()
    assert done.status == Refund.MANUAL
    assert done.manual_reference == "bank transfer 42"
    assert payment.status == Payment.REFUNDED
    assert refunds.queue() == []
    assert AuditEntry.objects.filter(action="refund.marked_done").count() == 1
    with pytest.raises(BookingError):
        refunds.mark_done_by_hand(refund.pk, "again", owner)
    # Another worker finishing it later changes nothing.
    assert refunds.process_refund(refund.pk) == Refund.MANUAL


def test_a_refund_is_split_over_the_orders_payments() -> None:
    tenant = TenantSettings.load()
    tenant.price_difference_mode = "link"
    tenant.save()
    order, first = paid_online(["B1"])  # 3000
    change = corrections.start_seat_change(order.pk, "B1", "A1", make_user("manager"), "link")
    payments.start_change_checkout(change.pk, "https://shop/return")
    second = order.payments.exclude(pk=first.pk).get()  # the 2000 difference
    headers, body = fake().make_webhook(second.session_id, 2000, second.currency_code)
    payments.handle_event(fake().verify_webhook(headers, body), "fake")
    made = refunds.create_refunds(order.pk, 4000, Refund.STAFF)
    assert sorted(r.amount_minor for r in made) == [1000, 3000]
    assert {r.payment_id for r in made} == {first.pk, second.pk}
    assert refunds.process_all(made) == [Refund.SUCCEEDED, Refund.SUCCEEDED]
    assert refunds.refundable_left(order.pk) == 1000
    # The first payment is used up, so the next refund draws on the second alone.
    (rest,) = refunds.create_refunds(order.pk, 500, Refund.STAFF)
    assert rest.payment_id == second.pk


def test_a_late_payment_with_no_seats_is_a_purchase_error_refund() -> None:
    from tests.booking.helpers import pending_order
    from venue_ticketing.booking.models import Order

    occurrence = on_sale_occurrence()
    order, _ = pending_order(["A1"], 1, occurrence)
    payments.start_checkout(order.pk, "https://shop/return")
    payment = order.payments.get()
    late = order.expires_at + timedelta(minutes=5)
    services.expire_orders(late)
    services.create_hold(guest(2), occurrence.pk, ["A1"], now=late)
    headers, body = fake().make_webhook(payment.session_id, 5000, payment.currency_code)
    event = fake().verify_webhook(headers, body)
    assert payments.handle_event(event, "fake", late) == services.SEATS_GONE
    (refund,) = Refund.objects.all()
    assert refund.route == Refund.PURCHASE_ERROR
    assert refund.status == Refund.SUCCEEDED
    # A second notice for the same payment finds nothing left to give back.
    again = refunds.save_purchase_error(payment, "repeat")
    assert again == []
    assert Refund.objects.count() == 1
    order.refresh_from_db()
    assert order.status == Order.REFUNDED


def test_a_failed_automatic_refund_waits_for_the_job() -> None:
    from tests.booking.helpers import pending_order

    occurrence = on_sale_occurrence()
    order, _ = pending_order(["A1"], 1, occurrence)
    payments.start_checkout(order.pk, "https://shop/return")
    payment = order.payments.get()
    late = order.expires_at + timedelta(minutes=5)
    services.expire_orders(late)
    services.create_hold(guest(2), occurrence.pk, ["A1"], now=late)
    fake().fail_refund = True
    headers, body = fake().make_webhook(payment.session_id, 5000, payment.currency_code)
    payments.handle_event(fake().verify_webhook(headers, body), "fake", late)
    (refund,) = Refund.objects.all()
    assert refund.status == Refund.FAILED
    fake().fail_refund = False
    refunds.retry_due()
    refund.refresh_from_db()
    assert refund.status == Refund.SUCCEEDED
