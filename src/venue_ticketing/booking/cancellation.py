"""Cancelling tickets. This never moves money: refunds are a separate process (payments app).

Cancelling is one transaction. It voids the chosen tickets, makes their seats available again
(unless the seat itself is out of service, which has its own flag), and is audited. The
cancellation stands whatever happens to a refund afterwards.
"""

from datetime import datetime
from uuid import UUID

from django.db import transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.catalog.services import db_now
from venue_ticketing.events.services import emit
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.services import void_tickets

from . import corrections
from .models import Order, OrderItem, SeatChange
from .services import BookingError, _set_lock_timeout

# Why a seat was cancelled. Used to decide what a showing-wide refund covers.
CAUSE_STAFF = "staff"
CAUSE_BUYER = "buyer"  # the buyer cancelled on the site
CAUSE_SHOWING = "showing"  # the showing or event was cancelled
CAUSE_START_OVER = "start_over"  # a postponement that starts over
CAUSE_POSTPONEMENT = "postponement"  # the buyer took a postponement refund


@transaction.atomic
def cancel_items(
    order_id: UUID,
    seat_keys: list[str],
    actor: User | None,
    cause: str,
    reason: str = "",
    now: datetime | None = None,
) -> list[OrderItem]:
    """Cancel some seats of a paid order, or all of them when ``seat_keys`` is empty.

    Raises ``already_cancelled`` when nothing is left to cancel, so pressing the button twice
    cancels once. Seats already used at the door are left as they are; only valid tickets are
    voided.

    Args:
        order_id: Primary key of the paid order.
        seat_keys: Seats to cancel; empty means every seat still active.
        actor: The staff user, or None when a buyer or a system job cancels.
        cause: Why the seats are cancelled (staff, buyer, showing, start over or postponement).
        reason: Free-text reason, kept in the audit log and sent to buyers.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The items that were cancelled.
    """
    _set_lock_timeout()
    now = now or db_now()
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status == Order.CANCELLED:
        raise BookingError("already_cancelled", "These tickets are already cancelled.", status=409)
    if order.status != Order.PAID:
        raise BookingError("order_not_paid", "Only a paid order can be cancelled.", status=409)
    active = list(order.items.select_for_update().filter(cancelled_at__isnull=True).order_by("id"))
    if seat_keys:
        wanted = set(seat_keys)
        chosen = [item for item in active if item.seat_key in wanted]
        missing = sorted(wanted - {item.seat_key for item in chosen})
        if missing:
            raise BookingError(
                "seat_not_in_order", "Some of those seats are not part of this order.", missing
            )
    else:
        chosen = active
    rows = {
        row.pk: row
        for row in OccurrenceSeat.objects.select_for_update()
        .filter(pk__in=[item.occurrence_seat_id for item in chosen])
        .order_by("id")
    }
    for item in chosen:
        void_tickets(item)
        row = rows[item.occurrence_seat_id]
        if row.status == OccurrenceSeat.SOLD and row.order_item_id == item.pk:  # pragma: no branch
            row.status = OccurrenceSeat.AVAILABLE
            row.order_item_id = None
            row.save(update_fields=["status", "order_item_id", "updated_at"])
        # A seat change waiting for payment on this seat can no longer happen.
        for change in SeatChange.objects.filter(order_item=item, status=SeatChange.WAITING):
            corrections.expire_change(change.pk)
        item.cancelled_at = now
        item.cancel_cause = cause
        item.save(update_fields=["cancelled_at", "cancel_cause", "updated_at"])
    if len(chosen) == len(active):
        order.status = Order.CANCELLED
        order.save(update_fields=["status", "updated_at"])
    keys = sorted(item.seat_key for item in chosen)
    record(
        actor,
        "order.cancelled",
        f"Cancelled {len(chosen)} ticket(s) of order {order.reference}",
        order,
        {"seat_keys": keys, "cause": cause, "reason": reason[:300]},
    )
    emit("order.cancelled", {"order_id": str(order.pk), "seat_keys": keys, "cause": cause})
    return chosen


def active_items(order: Order) -> list[OrderItem]:
    """The seats of an order that are still the buyer's.

    Args:
        order: The order concerned.

    Returns:
        The order items that are not cancelled.
    """
    return [item for item in order.items.all() if item.cancelled_at is None]


def has_used_ticket(order: Order) -> bool:
    """Whether any seat still held by the buyer was already used at the door.

    Args:
        order: The order concerned.

    Returns:
        True when a ticket was already scanned at the door.
    """
    return Ticket.objects.filter(
        order_item__order=order, order_item__cancelled_at__isnull=True, status=Ticket.USED
    ).exists()
