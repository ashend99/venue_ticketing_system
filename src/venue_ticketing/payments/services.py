"""Starting payments and handling the provider's notifications."""

import logging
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


def _refund_late_payment(payment: Payment) -> None:
    """The buyer paid but got nothing: send the money back (a purchase-error refund).

    The refund is saved first. If the provider fails, it is retried later and then queued for staff,
    so the order is never left half done.

    Args:
        payment: The payment that arrived too late to be used.
    """
    refunds.refund_purchase_error(payment, "Paid, but the seats were no longer available.")


def handle_event(event: ProviderEvent, provider_name: str, now: datetime | None = None) -> str:
    """Process a verified notification. Returns what happened, for the log and tests.

    A repeat of an event already seen does nothing. A wrong amount or currency sells nothing.

    Args:
        event: The verified provider event.
        provider_name: Name of the provider that sent it, kept with the event for the record.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        What happened: duplicate, unknown_session, failed, ignored, amount_mismatch, or the
        outcome of finishing the order.
    """
    try:
        with transaction.atomic():
            PaymentEvent.objects.create(
                provider=provider_name, event_id=event.event_id, kind=event.kind
            )
    except IntegrityError:
        return "duplicate"

    payment = Payment.objects.select_related("order").filter(session_id=event.session_id).first()
    if payment is None:
        return "unknown_session"
    if event.kind == FAILED:
        Payment.objects.filter(pk=payment.pk, status=Payment.CREATED).update(status=Payment.FAILED)
        return "failed"
    if event.kind != SUCCEEDED:
        return "ignored"
    if event.amount_minor != payment.amount_minor or event.currency_code != payment.currency_code:
        # Never sell on a mismatch. The team is alerted through the error log.
        logger.error("payment amount mismatch", extra={"payment_id": str(payment.pk)})
        return "amount_mismatch"

    Payment.objects.filter(pk=payment.pk, status=Payment.CREATED).update(status=Payment.SUCCEEDED)
    if payment.seat_change_id is not None:
        return _handle_change_payment(payment, now)
    result = booking.finalise_paid_order(payment.order_id, now)
    if result == booking.SEATS_GONE:
        payment.refresh_from_db()
        _refund_late_payment(payment)
    return result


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


def _handle_change_payment(payment: Payment, now: datetime | None) -> str:
    """A paid seat-change link: finish the swap, or refund the extra payment.

    Args:
        payment: The payment concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        What happened to the seat change after payment.
    """
    result = corrections.complete_paid_change(payment.seat_change_id, now)  # type: ignore[arg-type]
    if result == corrections.SEAT_GONE:
        _refund_late_payment(payment)
    elif result == corrections.COMPLETED:  # pragma: no branch
        emails.notify_seat_changed(Order.objects.get(pk=payment.order_id))
    return result
