"""Starting payments and handling the provider's notifications."""

import logging
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.booking import corrections, emails, services as booking
from venue_ticketing.booking.models import Order, SeatChange
from venue_ticketing.catalog.services import db_now

from . import refunds
from .models import Payment, PaymentEvent
from .providers import FAILED, SUCCEEDED, ProviderError, ProviderEvent, get_provider

logger = logging.getLogger(__name__)

UNKNOWN_SESSION = "unknown_session"
EXTRA_PAYMENT = "extra_payment"
SEATS_GONE_REASON = "Paid, but the seats were no longer available."


class PaymentUnavailableError(Exception):
    """The provider could not start a payment. The order is safe; retrying is fine."""


def start_checkout(order_id: UUID, return_url: str, now: datetime | None = None) -> str:
    """Create a hosted payment session for an unpaid order and return its address.

    The order was committed first, so a provider failure never loses it. Only a successful call
    makes a Payment and uses up an attempt.

    Args:
        order_id: Primary key of the order.
        return_url: Where the provider sends the buyer after paying.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The provider's checkout page address.
    """
    now = now or db_now()
    order = Order.objects.get(pk=order_id)
    if order.status != Order.PENDING or order.expires_at <= now:
        raise booking.BookingError(
            "order_not_payable", "This order can no longer be paid.", status=409
        )
    if order.payment_attempts >= settings.MAX_PAYMENT_ATTEMPTS:
        raise booking.BookingError(
            "order_not_payable", "Too many payment attempts. Please start again.", status=409
        )
    provider = get_provider()
    try:
        session = provider.create_checkout(
            order.reference, order.total_minor, order.currency_code, return_url, order.expires_at
        )
    except ProviderError as error:
        logger.warning("payment provider unavailable", extra={"provider": provider.name})
        raise PaymentUnavailableError(str(error)) from error
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order_id)
        locked.payment_attempts += 1
        locked.save(update_fields=["payment_attempts", "updated_at"])
        Payment.objects.create(
            order=locked,
            provider=provider.name,
            session_id=session.session_id,
            amount_minor=locked.total_minor,
            currency_code=locked.currency_code,
        )
    return session.url


def record_desk_payment(order: Order, method: str, reference: str, staff: User) -> Payment:
    """Record cash or a card machine payment taken by staff. It is saved once per order.

    A desk payment has no provider session, so it is left out of the provider's reconciliation
    and refunds of it go to staff to hand back by hand.

    Args:
        order: The order that was paid.
        method: "cash" or "card_machine".
        reference: The card machine slip number, or a cash note.
        staff: The staff member who took the money.

    Returns:
        The payment row (the existing one if this order already had a desk payment).
    """
    payment, _ = Payment.objects.get_or_create(
        session_id=f"desk-{order.pk}",
        defaults={
            "order": order,
            "provider": "desk",
            "method": method,
            "reference": reference.strip(),
            "staff": staff,
            "amount_minor": order.total_minor,
            "currency_code": order.currency_code,
            "status": Payment.SUCCEEDED,
        },
    )
    return payment


def finalise_free_order(order_id: UUID, now: datetime | None = None) -> str:
    """A zero-price order skips the provider and is finalised directly.

    Args:
        order_id: Primary key of the order.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The result of finalising: PAID_NOW, ALREADY_PAID or SEATS_GONE.
    """
    return booking.finalise_paid_order(order_id, now)


def handle_event(event: ProviderEvent, provider_name: str, now: datetime | None = None) -> str:
    """Process a verified notification. Returns what happened, for the log and tests.

    A repeat of an event already seen does nothing. A wrong amount or currency sells nothing.

    "Seen" and everything the event leads to are saved in one transaction. If that fails part way,
    nothing is kept, so the provider's next attempt is processed and not mistaken for a repeat.
    Calls to the outside world (refunds, email) are made only after it has committed.

    Args:
        event: The verified provider event.
        provider_name: Name of the provider that sent it, kept with the event for the record.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        What happened: duplicate, unknown_session, failed, ignored, amount_mismatch,
        extra_payment, or the outcome of finishing the order.
    """
    after: list[Callable[[], object]] = []
    with transaction.atomic():
        try:
            with transaction.atomic():
                PaymentEvent.objects.create(
                    provider=provider_name, event_id=event.event_id, kind=event.kind
                )
        except IntegrityError:
            return "duplicate"
        result = _apply(event, after, now)
        if result == UNKNOWN_SESSION:
            # Keep no record, so that the notice is looked at again when it is resent.
            transaction.set_rollback(True)
    for action in after:
        action()
    return result


def _apply(event: ProviderEvent, after: list[Callable[[], object]], now: datetime | None) -> str:
    """Do what a new event asks. The caller holds the transaction.

    Args:
        event: The verified provider event.
        after: Outside calls to make once the changes are committed are added to this list.
        now: The current time, or None to read the database clock.

    Returns:
        The same values as ``handle_event``, apart from duplicate.
    """
    payment = Payment.objects.filter(session_id=event.session_id).first()
    if payment is None:
        logger.warning("payment notice for an unknown session", extra={"kind": event.kind})
        return UNKNOWN_SESSION
    if event.kind == FAILED:
        Payment.objects.filter(pk=payment.pk, status=Payment.CREATED).update(status=Payment.FAILED)
        return "failed"
    if event.kind != SUCCEEDED:
        return "ignored"

    # Lock the order before reading the payment, so two notices for one order take turns.
    booking._set_lock_timeout()
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    payment.refresh_from_db()
    received_before = payment.status in (Payment.SUCCEEDED, Payment.REFUNDED)

    if event.amount_minor != payment.amount_minor or event.currency_code != payment.currency_code:
        # Never sell on a mismatch. The team is alerted through the error log.
        logger.error("payment amount mismatch", extra={"payment_id": str(payment.pk)})
        if not received_before:
            # Record what was really taken, then give exactly that back.
            payment.amount_minor = event.amount_minor
            payment.currency_code = event.currency_code
            _receive(payment)
            _give_back(payment, "The amount paid did not match the order.", after)
        return "amount_mismatch"
    if received_before:
        return booking.ALREADY_PAID

    _receive(payment)
    if payment.seat_change_id is not None:
        result = corrections.complete_paid_change(payment.seat_change_id, now)
        if result == corrections.COMPLETED:
            after.append(lambda: emails.notify_seat_changed(Order.objects.get(pk=order.pk)))
        elif result == corrections.ALREADY_DONE:
            _give_back(payment, "This seat change was already paid for.", after)
            return EXTRA_PAYMENT
        else:
            _give_back(payment, SEATS_GONE_REASON, after)
        return result
    if order.paid_at is not None:
        # Another payment already bought this order, even if it was cancelled since.
        _give_back(payment, "This order was already paid for.", after)
        return EXTRA_PAYMENT
    result = booking.finalise_paid_order(order.pk, now)
    if result == booking.SEATS_GONE:
        _give_back(payment, SEATS_GONE_REASON, after)
    return result


def _receive(payment: Payment) -> None:
    """Record that the money arrived, which also makes it refundable.

    Args:
        payment: The payment the provider reports as paid.
    """
    payment.status = Payment.SUCCEEDED
    payment.save(update_fields=["status", "amount_minor", "currency_code", "updated_at"])


def _give_back(payment: Payment, reason: str, after: list[Callable[[], object]]) -> None:
    """Refund a payment that bought nothing.

    The refund is saved now and sent after the commit: if sending fails, the background job
    retries it.

    Args:
        payment: The payment to return in full.
        reason: Why the money goes back.
        after: Outside calls to make once the changes are committed are added to this list.
    """
    owed = refunds.save_purchase_error(payment, reason)
    after.append(lambda: refunds.process_all(owed))


def start_change_checkout(change_id: UUID, return_url: str) -> str:
    """Create a payment link for the price difference of a seat change.

    Args:
        change_id: Primary key of the seat change.
        return_url: Where the provider sends the buyer after paying.

    Returns:
        The provider's checkout page address.
    """
    change = SeatChange.objects.select_related("order").get(pk=change_id)
    if change.status != SeatChange.WAITING or change.difference_minor <= 0:
        raise booking.BookingError(
            "order_not_payable", "This change is not waiting for payment.", status=409
        )
    provider = get_provider()
    try:
        session = provider.create_checkout(
            change.order.reference,
            change.difference_minor,
            change.order.currency_code,
            return_url,
            change.hold_expires_at,
        )
    except ProviderError as error:
        raise PaymentUnavailableError(str(error)) from error
    Payment.objects.create(
        order=change.order,
        seat_change=change,
        provider=provider.name,
        session_id=session.session_id,
        amount_minor=change.difference_minor,
        currency_code=change.order.currency_code,
    )
    return session.url
