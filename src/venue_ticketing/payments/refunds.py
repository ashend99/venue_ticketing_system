"""Refunds, kept apart from cancelling.

A refund is saved with its route first. A second step sends it to the provider with the
refund's own ID as the idempotency key, so a retry or a double click can never pay twice. A
refund the provider keeps refusing waits in a staff queue, where it can be retried or marked as
paid some other way. Nothing here cancels a ticket.
"""

import logging
from collections.abc import Iterable
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.booking import emails
from venue_ticketing.booking.models import Order, OrderItem
from venue_ticketing.booking.services import BookingError
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.services import emit

from .models import Payment, Refund
from .providers import ProviderError, get_provider

logger = logging.getLogger(__name__)

BUSY = "busy"
# Money that already left, or is on its way. Failed refunds still count: they are still owed.
_COUNTED = [
    Refund.PENDING,
    Refund.SUCCEEDED,
    Refund.FAILED,
    Refund.NEEDS_STAFF,
    Refund.MANUAL,
]
_PAID_OUT = [Refund.SUCCEEDED, Refund.MANUAL]


def _taken(payment: Payment) -> int:
    """How much of a payment is already refunded or promised back.

    Args:
        payment: The payment to check.

    Returns:
        Minor units already refunded or promised back.
    """
    total = payment.refunds.filter(status__in=_COUNTED).aggregate(total=Sum("amount_minor"))
    return int(total["total"] or 0)


def refundable_left(order_id: UUID) -> int:
    """What can still go back to this buyer: what they paid by the provider, minus refunds.

    Args:
        order_id: Primary key of the order.

    Returns:
        Minor units that can still be refunded.
    """
    payments = Payment.objects.filter(
        order_id=order_id, status__in=[Payment.SUCCEEDED, Payment.REFUNDED]
    )
    return sum(p.amount_minor - _taken(p) for p in payments)


def _attribute(order: Order, seat_keys: Iterable[str], amount: int) -> None:
    """Count a refund against the seats it is for, so each seat is refunded at most once.

    Args:
        order: The order whose seats the refund is counted against.
        seat_keys: Seats the refund is for; empty means spread over the open seats.
        amount: Refund amount in minor units.
    """
    left = amount
    for item in OrderItem.objects.select_for_update().filter(order=order, seat_key__in=seat_keys):
        add = min(left, item.price_minor - item.refunded_minor)
        if add > 0:
            item.refunded_minor += add
            item.save(update_fields=["refunded_minor", "updated_at"])
            left -= add


@transaction.atomic
def create_refunds(
    order_id: UUID,
    amount_minor: int,
    route: str,
    actor: User | None = None,
    reason: str = "",
    seat_keys: Iterable[str] = (),
    approval_id: UUID | None = None,
    payment_id: UUID | None = None,
) -> list[Refund]:
    """Save the refunds for an amount, split over the order's payments. Calls no provider.

    Refused with no route, a zero amount, or more than was paid. The order is locked, so two
    requests at once cannot together refund more than the buyer paid.

    Args:
        order_id: Primary key of the order.
        amount_minor: Total to refund in minor units.
        route: How the refund is classed: purchase_error, staff, postponement_offer or
            site_policy.
        actor: The staff user behind the refund, or None when the system or a buyer did it.
        reason: Why the money goes back.
        seat_keys: Seats the refund is for (may be empty).
        approval_id: ID of the approval spent for this refund, or None.
        payment_id: Take the money from this payment only, or None to use the oldest first.

    Returns:
        The refund rows saved, one per payment drawn on.
    """
    if route not in {value for value, _ in Refund.ROUTES}:
        raise BookingError("refund_route_required", "A refund needs a reason route.")
    if amount_minor <= 0:
        raise BookingError("refund_amount_invalid", "The refund must be more than zero.")
    order = Order.objects.select_for_update().get(pk=order_id)
    payments = list(
        Payment.objects.select_for_update()
        .filter(order=order, status__in=[Payment.SUCCEEDED, Payment.REFUNDED])
        .order_by("created_at", "id")
    )
    if payment_id is not None:
        payments = [p for p in payments if p.pk == payment_id]
    if amount_minor > sum(p.amount_minor - _taken(p) for p in payments):
        raise BookingError(
            "refund_exceeds_paid", "That is more than is left to refund on this order.", status=409
        )
    keys = list(seat_keys)
    made: list[Refund] = []
    left = amount_minor
    for payment in payments:
        part = min(left, payment.amount_minor - _taken(payment))
        if part <= 0:
            continue
        made.append(
            Refund.objects.create(
                order=order,
                payment=payment,
                route=route,
                amount_minor=part,
                currency_code=payment.currency_code,
                reason=reason[:300],
                seat_keys=keys,
                requested_by=actor,
                approval_id=approval_id,
            )
        )
        left -= part
    _attribute(order, keys, amount_minor)
    record(
        actor,
        "refund.created",
        f"Order {order.reference}: refund of {amount_minor} ({route})",
        order,
        {"route": route, "refund_ids": [str(r.pk) for r in made], "reason": reason[:300]},
    )
    return made


def _settle(refund: Refund) -> None:
    """After money went back: mark the payment refunded once all of it is.

    Args:
        refund: The refund that just succeeded.
    """
    payment = Payment.objects.select_for_update().get(pk=refund.payment_id)
    paid_out = payment.refunds.filter(status__in=_PAID_OUT).aggregate(t=Sum("amount_minor"))["t"]
    reference = refund.provider_reference or refund.manual_reference
    payment.refund_reference = reference
    if int(paid_out or 0) >= payment.amount_minor:
        payment.status = Payment.REFUNDED
    payment.save(update_fields=["refund_reference", "status", "updated_at"])


def process_refund(refund_id: UUID) -> str:
    """Send one refund to the provider. Safe to call again: a finished refund is left alone.

    Returns the refund's status afterwards, or ``busy`` if another worker has it right now.

    Args:
        refund_id: Primary key of the refund.

    Returns:
        The refund's status afterwards (succeeded, failed, needs_staff, or busy when another
        worker has it).
    """
    with transaction.atomic():
        refund = (
            Refund.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(pk=refund_id)
            .first()
        )
        if refund is None:
            return BUSY
        if refund.status in _PAID_OUT:
            return refund.status
        if refund.payment.method != Payment.PROVIDER:
            # Paid at the desk in cash or on a card machine: the provider cannot return it. Staff
            # hand the money back and mark the refund done by hand.
            refund.status = Refund.NEEDS_STAFF
            refund.last_error = "Paid at the desk. Hand the money back, then mark it done."
            refund.save(update_fields=["status", "last_error", "updated_at"])
            return refund.status
        refund.attempts += 1
        try:
            refund.provider_reference = get_provider().refund(
                refund.payment.session_id, refund.amount_minor, str(refund.pk)
            )
        except ProviderError as error:
            # The cancellation (if any) already stands; this only decides who tries next.
            refund.status = (
                Refund.NEEDS_STAFF
                if refund.attempts >= settings.MAX_REFUND_ATTEMPTS
                else Refund.FAILED
            )
            refund.last_error = str(error)[:300]
            refund.save(update_fields=["status", "attempts", "last_error", "updated_at"])
            logger.error("refund failed", extra={"refund_id": str(refund.pk)})
            return refund.status
        refund.status = Refund.SUCCEEDED
        refund.last_error = ""
        refund.save(
            update_fields=["status", "attempts", "last_error", "provider_reference", "updated_at"]
        )
        _settle(refund)
        _note_paid_back(refund)
        emit("order.refunded", {"order_id": str(refund.order_id), "refund_id": str(refund.pk)})
    order = Order.objects.select_related("contact").get(pk=refund.order_id)
    emails.notify_refunded(order, refund.amount_minor)
    return Refund.SUCCEEDED


def _note_paid_back(refund: Refund) -> None:
    """Write down that money went back, in the audit log and the server log.

    Call inside the transaction that marks the refund succeeded.

    Args:
        refund: The refund the provider has just accepted.
    """
    reference = refund.order.reference
    amount = TenantSettings.load().format_amount(refund.amount_minor)
    record(None, "refund.succeeded", f"Order {reference}: {amount} returned to the buyer", refund)
    logger.info(
        "refund succeeded",
        extra={"refund_id": str(refund.pk), "order_reference": reference, "amount": amount},
    )


def process_all(refunds: Iterable[Refund]) -> list[str]:
    """Send each refund and return the statuses, in order.

    Args:
        refunds: The refunds to send.

    Returns:
        The statuses, in the same order as the refunds.
    """
    return [process_refund(refund.pk) for refund in refunds]


def retry_due() -> int:
    """Housekeeping: send refunds that were saved but not sent, or that failed and can retry.

    Returns:
        Number of refunds sent or retried.
    """
    ids = list(
        Refund.objects.filter(status__in=[Refund.PENDING, Refund.FAILED]).values_list(
            "pk", flat=True
        )
    )
    for refund_id in ids:
        process_refund(refund_id)
    return len(ids)


def save_purchase_error(payment: Payment, reason: str) -> list[Refund]:
    """Record that a payment which bought nothing is to be given back. Calls no provider.

    Args:
        payment: The payment (provider-collected money) concerned.
        reason: Why the money goes back.

    Returns:
        The refunds saved, still to be sent; empty when the money was already given back.
    """
    try:
        # From this very payment: the one that bought the order must stay as it is.
        return create_refunds(
            payment.order_id,
            payment.amount_minor,
            Refund.PURCHASE_ERROR,
            reason=reason,
            payment_id=payment.pk,
        )
    except BookingError:
        # Already refunded by an earlier notification: nothing more to give back.
        return []


# ---- the staff queue --------------------------------------------------------------------------


def queue() -> list[Refund]:
    """Refunds that need a person: the provider keeps refusing them.

    Returns:
        The refunds waiting for staff, oldest first.
    """
    return list(
        Refund.objects.filter(status__in=[Refund.FAILED, Refund.NEEDS_STAFF]).select_related(
            "order__contact"
        )
    )


def retry_by_staff(refund_id: UUID, actor: User) -> str:
    """Try a stuck refund again, with a fresh set of attempts.

    Args:
        refund_id: Primary key of the refund.
        actor: The staff user retrying.

    Returns:
        The refund's status after the new attempt.
    """
    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund_id)
        if refund.status not in (Refund.FAILED, Refund.NEEDS_STAFF):
            raise BookingError(
                "refund_not_stuck", "That refund is not waiting for staff.", status=409
            )
        refund.status = Refund.PENDING
        refund.attempts = 0
        refund.save(update_fields=["status", "attempts", "updated_at"])
        record(
            actor, "refund.retried", f"Retried a refund for order {refund.order.reference}", refund
        )
    return process_refund(refund_id)


@transaction.atomic
def mark_done_by_hand(refund_id: UUID, reference: str, actor: User) -> Refund:
    """Staff paid this another way. It counts as refunded, with the reference saved.

    Args:
        refund_id: Primary key of the refund.
        reference: Where staff paid it (a bank transfer number, for example).
        actor: The staff user recording it.

    Returns:
        The refund, now marked as done.
    """
    if not reference.strip():
        raise BookingError("reference_required", "Enter how the money was paid back.")
    refund = Refund.objects.select_for_update().select_related("order").get(pk=refund_id)
    if refund.status not in (Refund.PENDING, Refund.FAILED, Refund.NEEDS_STAFF):
        raise BookingError("refund_not_stuck", "That refund is not waiting for staff.", status=409)
    refund.status = Refund.MANUAL
    refund.manual_reference = reference.strip()[:120]
    refund.save(update_fields=["status", "manual_reference", "updated_at"])
    _settle(refund)
    record(
        actor,
        "refund.marked_done",
        f"Order {refund.order.reference}: refund paid by hand",
        refund,
        {"reference": refund.manual_reference},
    )
    return refund
