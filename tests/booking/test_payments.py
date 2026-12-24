"""Payments: the fake provider, the webhook, repeats, mismatches, zero-price orders."""

import json
from datetime import timedelta
from typing import Any

import pytest
from django.test import override_settings

from tests.booking.helpers import api, guest, hold_seats, on_sale_occurrence, pending_order
from venue_ticketing.booking import services
from venue_ticketing.booking.models import Order
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.payments import services as payments
from venue_ticketing.payments.models import Payment, PaymentEvent, Refund
from venue_ticketing.payments.providers import (
    FAILED,
    SUCCEEDED,
    FakeProvider,
    InvalidSignatureError,
    ProviderError,
    get_provider,
)
from venue_ticketing.tickets.models import Ticket

pytestmark = pytest.mark.django_db


def fake() -> FakeProvider:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    return provider


@pytest.fixture(autouse=True)
def reset_fake() -> None:
    fake().fail_checkout = False
    fake().fail_refund = False


def started() -> tuple[Order, Payment]:
    order, _ = pending_order()
    payments.start_checkout(order.pk, "https://shop/return")
    return order, order.payments.get()


def notification(
    payment: Payment, kind: str = SUCCEEDED, amount: int | None = None, event_id: str | None = None
) -> tuple[dict[str, str], bytes]:
    return fake().make_webhook(
        payment.session_id,
        payment.amount_minor if amount is None else amount,
        payment.currency_code,
        kind,
        event_id,
    )


def send(payment: Payment, **kwargs: Any) -> Any:
    headers, body = notification(payment, **kwargs)
    return api().post(
        "/api/v1/payments/webhook", data=body, content_type="application/json", headers=headers
    )


def handle_late(payment: Payment, when: Any) -> str:
    headers, body = notification(payment)
    return payments.handle_event(fake().verify_webhook(headers, body), "fake", when)


def test_a_paid_webhook_finalises_the_order() -> None:
    order, payment = started()
    assert send(payment).status_code == 200
    order.refresh_from_db()
    payment.refresh_from_db()
    assert order.status == Order.PAID
    assert payment.status == Payment.SUCCEEDED
    assert Ticket.objects.count() == 2


def test_repeated_webhooks_create_one_result() -> None:
    _, payment = started()
    for _ in range(3):
        assert send(payment, event_id="evt_same").status_code == 200
    assert PaymentEvent.objects.count() == 1
    assert Ticket.objects.count() == 2
    assert send(payment, event_id="evt_same").json()["result"] == "duplicate"


def test_a_different_event_for_a_paid_order_is_harmless() -> None:
    _, payment = started()
    send(payment)
    assert send(payment).json()["result"] == services.ALREADY_PAID
    assert Ticket.objects.count() == 2


def test_a_forged_webhook_is_rejected() -> None:
    order, payment = started()
    _, body = notification(payment)
    response = api().post(
        "/api/v1/payments/webhook",
        data=body,
        content_type="application/json",
        headers={"X-Fake-Signature": "nope"},
    )
    assert response.status_code == 400
    order.refresh_from_db()
    assert order.status == Order.PENDING
    with pytest.raises(InvalidSignatureError):
        fake().verify_webhook({}, b"{}")


def test_an_amount_mismatch_sells_nothing() -> None:
    order, payment = started()
    assert send(payment, amount=1).json()["result"] == "amount_mismatch"
    order.refresh_from_db()
    assert order.status == Order.PENDING
    assert not Ticket.objects.exists()
    # What was really taken is recorded and sent back; the buyer can still pay properly.
    payment.refresh_from_db()
    (refund,) = Refund.objects.all()
    assert (refund.amount_minor, refund.status) == (1, Refund.SUCCEEDED)
    assert payment.status == Payment.REFUNDED
    assert send(payment, amount=2).json()["result"] == "amount_mismatch"
    assert Refund.objects.count() == 1
    payments.start_checkout(order.pk, "https://shop/return")
    second = order.payments.exclude(pk=payment.pk).get()
    assert send(second).json()["result"] == services.PAID_NOW


def test_a_failed_payment_marks_the_attempt_and_allows_a_retry() -> None:
    order, payment = started()
    assert send(payment, kind=FAILED).json()["result"] == "failed"
    payment.refresh_from_db()
    assert payment.status == Payment.FAILED
    assert payments.start_checkout(order.pk, "https://shop/return")
    assert order.payments.count() == 2


def test_unknown_sessions_and_other_events_are_ignored() -> None:
    _, payment = started()
    headers, body = fake().make_webhook("nope", 1, "USD")
    response = api().post(
        "/api/v1/payments/webhook", data=body, content_type="application/json", headers=headers
    )
    # Not accepted and not remembered, so the provider sends it again.
    assert response.status_code == 404
    assert not PaymentEvent.objects.exists()
    assert send(payment, kind="payment.pending").json()["result"] == "ignored"


def test_payment_after_the_hold_expired_still_sells_free_seats() -> None:
    order, payment = started()
    late = order.expires_at + timedelta(minutes=5)
    services.expire_orders(late)
    assert handle_late(payment, late) == services.PAID_NOW


def test_payment_after_the_seats_were_resold_is_refunded() -> None:
    order, payment = started()
    late = order.expires_at + timedelta(minutes=5)
    services.expire_orders(late)
    services.create_hold(guest(2), order.occurrence_id, ["A1"], now=late)
    assert handle_late(payment, late) == services.SEATS_GONE
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == Payment.REFUNDED
    assert payment.refund_reference
    assert order.status == Order.REFUNDED


def test_a_failed_automatic_refund_is_left_for_a_person() -> None:
    order, payment = started()
    late = order.expires_at + timedelta(minutes=5)
    services.expire_orders(late)
    services.create_hold(guest(2), order.occurrence_id, ["A1"], now=late)
    fake().fail_refund = True
    with pytest.raises(ProviderError):
        fake().refund("x", 1, "key")
    handle_late(payment, late)
    payment.refresh_from_db()
    assert payment.status == Payment.SUCCEEDED
    assert not payment.refund_reference


def test_a_provider_outage_keeps_the_order() -> None:
    order, _ = pending_order()
    fake().fail_checkout = True
    with pytest.raises(payments.PaymentUnavailableError):
        payments.start_checkout(order.pk, "https://shop/return")
    order.refresh_from_db()
    assert order.status == Order.PENDING
    assert order.payment_attempts == 0
    fake().fail_checkout = False
    assert payments.start_checkout(order.pk, "https://shop/return")


def test_payment_attempts_are_limited() -> None:
    order, _ = pending_order()
    for _ in range(3):
        payments.start_checkout(order.pk, "https://shop/return")
    with pytest.raises(services.BookingError) as error:
        payments.start_checkout(order.pk, "https://shop/return")
    assert error.value.code == "order_not_payable"


def test_an_expired_or_paid_order_cannot_start_payment() -> None:
    order, _ = pending_order()
    with pytest.raises(services.BookingError):
        payments.start_checkout(order.pk, "x", order.expires_at + timedelta(seconds=1))
    services.finalise_paid_order(order.pk)
    with pytest.raises(services.BookingError):
        payments.start_checkout(order.pk, "x")


def test_a_zero_price_order_skips_the_provider() -> None:
    occurrence = on_sale_occurrence(price_front=0)
    hold = hold_seats(occurrence, ["A1"])
    order, _ = services.create_order(guest(), hold.pk, "free@example.com", "", True)
    assert order.total_minor == 0
    assert payments.finalise_free_order(order.pk) == services.PAID_NOW
    assert not Payment.objects.exists()
    assert Ticket.objects.count() == 1
    assert OccurrenceSeat.objects.filter(status=OccurrenceSeat.SOLD).count() == 1


def test_the_fake_pay_page_sends_a_signed_notification_in_development() -> None:
    order, payment = started()
    with override_settings(DEBUG=True):
        response = api().post(
            f"/api/v1/payments/fake/{payment.session_id}/pay", {"outcome": "pay"}, format="json"
        )
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == Order.PAID


def test_the_fake_pay_page_can_fail_and_is_off_in_production() -> None:
    _, payment = started()
    url = f"/api/v1/payments/fake/{payment.session_id}/pay"
    with override_settings(DEBUG=True):
        assert api().post(url, {"outcome": "fail"}, format="json").json()["result"] == "failed"
        assert api().post("/api/v1/payments/fake/nope/pay", {}, format="json").status_code == 404
    assert api().post(url, {}, format="json").status_code == 404


def test_the_configured_provider_is_the_fake_one() -> None:
    assert get_provider().name == "fake"
    assert json.loads(fake().make_webhook("s", 1, "USD")[1])["session_id"] == "s"


def test_a_failure_while_finalising_leaves_the_notice_to_be_processed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order, payment = started()
    headers, body = notification(payment)
    event = fake().verify_webhook(headers, body)

    def fail(*args: Any) -> str:
        raise RuntimeError("the database went away")

    with monkeypatch.context() as broken:
        broken.setattr(services, "finalise_paid_order", fail)
        with pytest.raises(RuntimeError):
            payments.handle_event(event, "fake")
    payment.refresh_from_db()
    assert payment.status == Payment.CREATED
    assert not PaymentEvent.objects.exists()

    # The provider sends the same notice again, and this time the buyer gets the tickets.
    assert payments.handle_event(event, "fake") == services.PAID_NOW
    order.refresh_from_db()
    assert order.status == Order.PAID
    assert Ticket.objects.count() == 2
    assert payments.handle_event(event, "fake") == "duplicate"


def test_a_second_payment_for_a_paid_order_is_returned_in_full() -> None:
    order, first = started()
    payments.start_checkout(order.pk, "https://shop/return")
    second = order.payments.exclude(pk=first.pk).get()
    assert send(first).json()["result"] == services.PAID_NOW
    # The provider may report the same payment again under a new ID: nothing to give back.
    assert send(first).json()["result"] == services.ALREADY_PAID
    assert not Refund.objects.exists()

    assert send(second).json()["result"] == "extra_payment"

    (refund,) = Refund.objects.all()
    assert refund.payment_id == second.pk
    assert (refund.amount_minor, refund.status) == (second.amount_minor, Refund.SUCCEEDED)
    first.refresh_from_db()
    second.refresh_from_db()
    order.refresh_from_db()
    assert (first.status, second.status) == (Payment.SUCCEEDED, Payment.REFUNDED)
    assert order.status == Order.PAID
    assert not order.items.filter(refunded_minor__gt=0).exists()
    assert Ticket.objects.filter(status=Ticket.VALID).count() == 2
