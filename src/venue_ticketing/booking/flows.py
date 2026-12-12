"""Cancel and refund flows for one order, from the buyer's side and the staff's side.

Cancelling (``cancellation``) and refunding (``payments.refunds``) stay separate processes with
separate records. These functions only chain them, and a failed refund never undoes a
cancellation.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.catalog.models import Occurrence, Postponement
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings, clean_cancellation_rules
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Refund

from . import cancellation, codes
from .models import Order, OrderCode, OrderItem
from .services import BookingError

# What a buyer is told when cancelling on the site is not possible.
_REASONS = {
    "not_offered": "Cancelling on the site is not offered for this order.",
    "not_paid": "Only a paid order can be cancelled.",
    "showing_changed": "This date was cancelled or postponed. Please contact us.",
    "ticket_used": "A ticket of this order was already used.",
    "too_late": "It is too late to cancel this order on the site.",
    "nothing_left": "These tickets are already cancelled.",
}


@dataclass
class CancelQuote:
    """What cancelling on the site would do right now."""

    available: bool
    reason: str = ""
    percent: int = 0
    refund_minor: int = 0
    cutoff_at: datetime | None = None


def _value(items: list[OrderItem]) -> int:
    """Add up the price of some order items.

    Args:
        items: Order items to add up.

    Returns:
        Total price of the items in minor units.
    """
    return sum(item.price_minor for item in items)


def site_cancel_quote(order: Order, now: datetime | None = None) -> CancelQuote:
    """Work out whether the buyer may cancel on the site, and how much comes back.

    Uses the rules saved on the order at purchase, never today's settings, and only while the tenant
    still has the policy on. The refund is a whole-number share of what was paid and never more than
    the provider can still return.

    Args:
        order: The order concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        A quote saying whether cancelling is open, the refund share and the cut-off time.
    """
    now = now or db_now()
    if order.cancellation_rules is None or not TenantSettings.load().site_cancellation_enabled:
        return CancelQuote(False, "not_offered")
    if order.status == Order.CANCELLED:
        return CancelQuote(False, "nothing_left")
    if order.status != Order.PAID:
        return CancelQuote(False, "not_paid")
    if order.occurrence.status not in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        return CancelQuote(False, "showing_changed")
    items = cancellation.active_items(order)
    if not items:
        return CancelQuote(False, "nothing_left")  # pragma: no cover - the order would be cancelled
    if cancellation.has_used_ticket(order):
        return CancelQuote(False, "ticket_used")
    rules = clean_cancellation_rules(order.cancellation_rules)
    start = order.occurrence.starts_at
    cutoff = start - timedelta(hours=rules[-1]["hours_before"])
    hours_left = (start - now).total_seconds() / 3600
    for rule in rules:  # longest notice first
        if hours_left >= rule["hours_before"]:
            amount = _value(items) * rule["percent"] // 100
            return CancelQuote(
                True,
                percent=rule["percent"],
                refund_minor=min(amount, refunds.refundable_left(order.pk)),
                cutoff_at=cutoff,
            )
    return CancelQuote(False, "too_late", cutoff_at=cutoff)


def postponement_offer(order: Order, now: datetime | None = None) -> dict[str, Any] | None:
    """The refund a postponement offers this order right now, if any.

    Args:
        order: The order concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        A dict describing the refund offer, or None when there is none.
    """
    now = now or db_now()
    plan = order.occurrence.postponements.first()
    if (
        plan is None
        or order.contact_id is None
        or plan.option != Postponement.KEEP_REFUND
        or plan.refund_until is None
        or now > plan.refund_until
        or order.status != Order.PAID
        or cancellation.has_used_ticket(order)
    ):
        return None
    amount = _value(cancellation.active_items(order)) * plan.refund_percent // 100
    return {
        "until": plan.refund_until,
        "percent": plan.refund_percent,
        "refund_minor": min(amount, refunds.refundable_left(order.pk)),
    }


# ---- the buyer ---------------------------------------------------------------------------------


def start_buyer_request(order: Order, purpose: str, now: datetime | None = None) -> str:
    """Check a buyer may ask, then make the code to email them. Raises if they may not.

    Args:
        order: The order concerned.
        purpose: What the code is for: cancel or postponement_refund.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The code to email the buyer.
    """
    if purpose == OrderCode.CANCEL:
        quote = site_cancel_quote(order, now)
        if not quote.available:
            raise BookingError(quote.reason, _REASONS[quote.reason], status=409)
    elif postponement_offer(order, now) is None:
        raise BookingError(
            "refund_not_available", "No refund is on offer for this order.", status=409
        )
    return codes.issue_code(order, purpose, now)


def buyer_cancel(order_id: UUID, code: str, now: datetime | None = None) -> CancelQuote:
    """The buyer cancels on the site under the rules saved with the order.

    Args:
        order_id: Primary key of the order.
        code: The six-digit code the buyer was emailed.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The quote that was applied (refund share and amount).
    """
    now = now or db_now()
    order = Order.objects.select_related("occurrence").get(pk=order_id)
    codes.use_code(order, OrderCode.CANCEL, code, now)
    with transaction.atomic():
        locked = Order.objects.select_for_update().select_related("occurrence").get(pk=order_id)
        quote = site_cancel_quote(locked, now)
        if not quote.available:
            raise BookingError(quote.reason, _REASONS[quote.reason], status=409)
        items = cancellation.cancel_items(
            order_id, [], None, cancellation.CAUSE_BUYER, "Cancelled on the site", now
        )
        saved = _save_refund(
            order_id, quote.refund_minor, Refund.SITE_POLICY, None, "Cancelled on the site", items
        )
    refunds.process_all(saved)
    return quote


def buyer_postponement_refund(
    order_id: UUID, code: str, now: datetime | None = None
) -> dict[str, Any]:
    """The buyer takes the refund a postponement offered. One refund, however often they ask.

    Args:
        order_id: Primary key of the order.
        code: The six-digit code the buyer was emailed.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        A dict with the refund amount.
    """
    now = now or db_now()
    order = Order.objects.select_related("occurrence").get(pk=order_id)
    codes.use_code(order, OrderCode.POSTPONEMENT_REFUND, code, now)
    with transaction.atomic():
        locked = Order.objects.select_for_update().select_related("occurrence").get(pk=order_id)
        offer = postponement_offer(locked, now)
        if offer is None:
            raise BookingError(
                "refund_not_available", "No refund is on offer for this order.", status=409
            )
        items = cancellation.cancel_items(
            order_id,
            [],
            None,
            cancellation.CAUSE_POSTPONEMENT,
            "Refund offered for a postponement",
            now,
        )
        saved = _save_refund(
            order_id,
            offer["refund_minor"],
            Refund.POSTPONEMENT_OFFER,
            None,
            "Postponement refund",
            items,
        )
    refunds.process_all(saved)
    return offer


def _save_refund(
    order_id: UUID,
    amount_minor: int,
    route: str,
    actor: User | None,
    reason: str,
    items: list[OrderItem],
    approval_id: UUID | None = None,
) -> list[Refund]:
    """Save the refund for cancelled seats, if there is anything to give back.

    Args:
        order_id: Primary key of the order.
        amount_minor: Amount to refund in minor units.
        route: How the refund is classed: purchase_error, staff, postponement_offer or
            site_policy.
        actor: Staff user asking for it, or None for a buyer.
        reason: Why the money goes back.
        items: The cancelled order items the refund is for.
        approval_id: Approval spent for the refund, if any.

    Returns:
        The refunds saved (empty when nothing is owed).
    """
    if amount_minor <= 0:
        return []
    return refunds.create_refunds(
        order_id,
        amount_minor,
        route,
        actor,
        reason,
        [item.seat_key for item in items],
        approval_id,
    )


# ---- staff -------------------------------------------------------------------------------------


def staff_cancel(
    order_id: UUID,
    seat_keys: list[str],
    actor: User,
    reason: str,
    refund_minor: int | None,
    approval_id: UUID | None = None,
    now: datetime | None = None,
) -> tuple[list[OrderItem], list[Refund]]:
    """Cancel tickets, and optionally refund in the same action ("Cancel and refund").

    The cancellation stands even when the refund later fails at the provider. Call inside the
    transaction that checked the actor's permissions, so a refusal leaves nothing behind.

    Args:
        order_id: Primary key of the order.
        seat_keys: Keys of the seats concerned (for example "A1").
        actor: The staff user cancelling.
        reason: Free-text reason, kept in the audit log and sent to buyers.
        refund_minor: Refund to make together with the cancellation, in minor units; None means
            no refund.
        approval_id: ID of an approved request that lets a needs-approval role act; spent in the
            same transaction.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The items cancelled and any refunds saved.
    """
    with transaction.atomic():
        items = cancellation.cancel_items(
            order_id, seat_keys, actor, cancellation.CAUSE_STAFF, reason, now
        )
        saved = _save_refund(
            order_id, refund_minor or 0, Refund.STAFF, actor, reason, items, approval_id
        )
    return items, saved


def staff_refund(
    order_id: UUID,
    amount_minor: int,
    seat_keys: list[str],
    actor: User,
    reason: str,
    approval_id: UUID | None = None,
) -> list[Refund]:
    """A refund on its own. It does not cancel anything.

    Args:
        order_id: Primary key of the order.
        amount_minor: Amount to refund in minor units.
        seat_keys: Keys of the seats concerned (for example "A1").
        actor: The staff user refunding.
        reason: Free-text reason, kept in the audit log and sent to buyers.
        approval_id: ID of an approved request that lets a needs-approval role act; spent in the
            same transaction.

    Returns:
        The refunds saved.
    """
    return refunds.create_refunds(
        order_id, amount_minor, Refund.STAFF, actor, reason, seat_keys, approval_id
    )


def default_refund(order: Order, seat_keys: list[str]) -> int:
    """The amount the screen fills in: what is still owed for the chosen seats.

    Args:
        order: The order concerned.
        seat_keys: Keys of the seats concerned (for example "A1").

    Returns:
        Amount in minor units still owed for those seats.
    """
    wanted = set(seat_keys)
    items = [i for i in order.items.all() if not wanted or i.seat_key in wanted]
    owed = sum(i.price_minor - i.refunded_minor for i in items)
    return min(owed, refunds.refundable_left(order.pk))
