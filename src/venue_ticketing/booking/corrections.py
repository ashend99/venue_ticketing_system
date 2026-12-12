"""Staff corrections to a paid order: fixing the email and changing a seat.

Each correction is one transaction and is audited. Nothing moves money by itself: a higher
price is collected or waived by a person, and a lower price leaves a refund for a separate,
permitted action (phase 5).
"""

import secrets
from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.tickets.services import issue_ticket, void_tickets
from venue_ticketing.venues.models import Seat

from .models import Contact, Order, OrderItem, SeatChange
from .services import BookingError, _set_lock_timeout, hash_token, seat_is_free

# What staff may choose for a higher price.
SETTLE_DESK = "desk"
SETTLE_LINK = "link"
SETTLE_WAIVE = "waive"


def _paid_order(order_id: UUID) -> Order:
    """Lock a paid order, or refuse.

    Args:
        order_id: Primary key of the order.

    Returns:
        The paid order, locked for update.
    """
    order = Order.objects.select_for_update(of=("self",)).select_related("contact").get(pk=order_id)
    if order.status != Order.PAID:
        raise BookingError("order_not_paid", "Only a paid order can be corrected.", status=409)
    return order


# ---- email ------------------------------------------------------------------------------------


@transaction.atomic
def correct_email(order_id: UUID, new_email: str, actor: User) -> tuple[Order, str | None, str]:
    """Move an order to a corrected email: new codes, a new link, and the old ones stop working.

    Returns ``(order, old_email, new_link_token)``. The caller sends the emails after the commit.

    Args:
        order_id: Primary key of the order.
        new_email: The corrected email address.
        actor: The staff user doing this (recorded in the audit log).

    Returns:
        The order, the old email address and the new access token.
    """
    _set_lock_timeout()
    order = _paid_order(order_id)
    old_email = order.contact.email if order.contact is not None else None
    address = new_email.strip().lower()
    if address == old_email:
        raise BookingError("same_email", "That is already the order's email.")
    contact, _ = Contact.objects.get_or_create(email=address)
    token = secrets.token_urlsafe(32)
    order.contact = contact
    order.link_token_hash = hash_token(token)
    # The browser that made the order loses access: the old link and cookie must not keep working.
    order.guest_id = None
    order.confirmation_sent_at = None
    order.save(
        update_fields=[
            "contact",
            "link_token_hash",
            "guest_id",
            "confirmation_sent_at",
            "updated_at",
        ]
    )
    now = db_now()
    for item in order.items.filter(cancelled_at__isnull=True):
        void_tickets(item)
        issue_ticket(item, order.occurrence, now)
    record(
        actor,
        "order.email_corrected",
        f"Changed the email of order {order.reference}",
        order,
        {"from": old_email, "to": address},
    )
    return order, old_email, token


# ---- seat change ------------------------------------------------------------------------------


def _expire_lapsed(order: Order, now: datetime) -> None:
    """Free the seats of this order's changes whose payment time has run out.

    Args:
        order: The order whose changes are checked.
        now: The current time; passed in by tests, otherwise read from the database clock.
    """
    for change in order.seat_changes.filter(status=SeatChange.WAITING, hold_expires_at__lte=now):
        _expire(change)


def _expire(change: SeatChange) -> None:
    """Mark a waiting seat change expired and free its held seat.

    Args:
        change: The seat change (SeatChange) concerned.
    """
    change.status = SeatChange.EXPIRED
    change.save(update_fields=["status", "updated_at"])
    OccurrenceSeat.objects.filter(
        pk=change.new_occurrence_seat_id, hold_id=change.pk, status=OccurrenceSeat.HELD
    ).update(status=OccurrenceSeat.AVAILABLE, hold_id=None, held_until=None)


def _choose_settlement(difference: int, settle: str, reference: str) -> str:
    """Work out how a price difference is settled, following the tenant's setting.

    Args:
        difference: New seat price minus old seat price, in minor units (negative when cheaper).
        settle: How a higher price is settled: "link", "desk" or "waive"; None follows the
            tenant setting.
        reference: Cash or card machine reference when the difference was paid at the desk.

    Returns:
        One of the SeatChange settlement values (none, refund_due, desk, link, waived).
    """
    if difference == 0:
        return SeatChange.NONE
    if difference < 0:
        return SeatChange.REFUND_DUE
    mode = TenantSettings.load().price_difference_mode
    allowed = {"desk": {SETTLE_DESK}, "link": {SETTLE_LINK}, "both": {SETTLE_DESK, SETTLE_LINK}}[
        mode
    ]
    allowed = allowed | {SETTLE_WAIVE}
    # With only one way to collect, staff need not name it.
    choice = settle or (next(iter(allowed - {SETTLE_WAIVE})) if mode != "both" else "")
    if choice not in allowed:
        raise BookingError(
            "settlement_required" if not settle else "settlement_not_allowed",
            "Choose how the price difference is settled."
            if not settle
            else "That way of settling is turned off in the settings.",
        )
    if choice == SETTLE_DESK and not reference.strip():
        raise BookingError("reference_required", "Enter the cash or card machine reference.")
    return {"desk": SeatChange.DESK, "link": SeatChange.LINK, "waive": SeatChange.WAIVED}[choice]


@transaction.atomic
def start_seat_change(
    order_id: UUID,
    old_seat_key: str,
    new_seat_key: str,
    actor: User,
    settle: str = "",
    reference: str = "",
    now: datetime | None = None,
) -> SeatChange:
    """Move one seat of a paid order to another seat of the same showing.

    The buyer keeps the old seat and ticket until the swap. Same or lower price, or a higher price
    settled at the desk or waived, swaps now. A payment link holds the new seat and waits.

    Args:
        order_id: Primary key of the order.
        old_seat_key: Key of the seat the buyer has now (for example "A1").
        new_seat_key: Key of the seat to move to.
        actor: The staff user doing this (recorded in the audit log).
        settle: How a higher price is settled: "link", "desk" or "waive"; None follows the
            tenant setting.
        reference: Cash or card machine reference when the difference was paid at the desk.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The new seat change, waiting for payment when a link is needed.
    """
    _set_lock_timeout()
    now = now or db_now()
    order = _paid_order(order_id)
    _expire_lapsed(order, now)
    item = (
        order.items.select_related("occurrence_seat")
        .filter(seat_key=old_seat_key, cancelled_at__isnull=True)
        .first()
    )
    if item is None:
        raise BookingError(
            "seat_not_in_order", "That seat is not part of this order.", [old_seat_key]
        )
    if not item.tickets.filter(status="valid").exists():
        raise BookingError(
            "ticket_not_valid", "That ticket was already used or cancelled.", [old_seat_key], 409
        )
    if order.seat_changes.filter(order_item=item, status=SeatChange.WAITING).exists():
        raise BookingError(
            "change_in_progress", "A change for this seat is waiting for payment.", status=409
        )
    if new_seat_key == old_seat_key:
        raise BookingError("same_seat", "Choose a different seat.")
    row = (
        OccurrenceSeat.objects.select_for_update(of=("self",))
        .select_related("seat", "tier")
        .filter(occurrence=order.occurrence, seat__seat_key=new_seat_key)
        .first()
    )
    if row is None or not seat_is_free(row, now) or row.seat.service_status != Seat.IN_SERVICE:
        # Nothing has changed: the buyer still has the old seat.
        raise BookingError("seat_unavailable", "That seat is not available.", [new_seat_key], 409)

    difference = row.price_minor - item.price_minor
    settlement = _choose_settlement(difference, settle, reference)
    minutes = TenantSettings.load().seat_change_hold_minutes
    change = SeatChange.objects.create(
        order=order,
        order_item=item,
        old_seat_key=old_seat_key,
        new_occurrence_seat=row,
        new_seat_key=new_seat_key,
        new_tier_name=row.tier.name,
        new_price_minor=row.price_minor,
        difference_minor=difference,
        settlement=settlement,
        reference=reference.strip(),
        hold_expires_at=now + timedelta(minutes=minutes),
        staff=actor,
    )
    if settlement == SeatChange.LINK:
        # The new seat is held for the buyer until they pay or the time runs out.
        row.status = OccurrenceSeat.HELD
        row.hold_id = change.pk
        row.held_until = change.hold_expires_at
        row.save(update_fields=["status", "hold_id", "held_until", "updated_at"])
        record(
            actor,
            "order.seat_change_started",
            f"Order {order.reference}: waiting for payment",
            order,
        )
        return change
    _swap(change, actor, now)
    return change


def _swap(change: SeatChange, actor: User | None, now: datetime) -> None:
    """The swap itself: old seat freed, new seat sold, old ticket void, new ticket issued.

    Args:
        change: The seat change to carry out.
        actor: The staff user doing this (recorded in the audit log).
        now: The current time; passed in by tests, otherwise read from the database clock.
    """
    order = Order.objects.select_for_update().get(pk=change.order_id)
    item = OrderItem.objects.select_for_update().get(pk=change.order_item_id)
    ids = sorted([item.occurrence_seat_id, change.new_occurrence_seat_id])
    rows = {
        r.pk: r
        for r in OccurrenceSeat.objects.select_for_update().filter(pk__in=ids).order_by("id")
    }
    new_row = rows[change.new_occurrence_seat_id]
    old_row = rows[item.occurrence_seat_id]
    mine = new_row.status == OccurrenceSeat.HELD and new_row.hold_id == change.pk
    if not mine and not seat_is_free(new_row, now):
        raise BookingError(
            "seat_unavailable", "That seat is not available.", [change.new_seat_key], 409
        )
    if not item.tickets.filter(status="valid").exists():
        raise BookingError(
            "ticket_not_valid", "That ticket was already used or cancelled.", status=409
        )

    old_row.status = OccurrenceSeat.AVAILABLE
    old_row.order_item_id = None
    old_row.save(update_fields=["status", "order_item_id", "updated_at"])
    new_row.status = OccurrenceSeat.SOLD
    new_row.order_item_id = item.pk
    new_row.hold_id = None
    new_row.held_until = None
    new_row.save(update_fields=["status", "order_item_id", "hold_id", "held_until", "updated_at"])

    item.occurrence_seat = new_row
    item.seat_key = change.new_seat_key
    item.tier_name = change.new_tier_name
    item.price_minor = change.new_price_minor
    item.save(
        update_fields=["occurrence_seat", "seat_key", "tier_name", "price_minor", "updated_at"]
    )
    void_tickets(item)
    issue_ticket(item, order.occurrence, now)
    # Only money that was really collected changes what the order cost.
    if change.settlement in (SeatChange.DESK, SeatChange.LINK):
        order.total_minor += change.difference_minor
        order.save(update_fields=["total_minor", "updated_at"])
    change.status = SeatChange.DONE
    change.done_at = now
    change.save(update_fields=["status", "done_at", "updated_at"])
    record(
        actor,
        "order.seat_changed",
        f"Order {order.reference}: {change.old_seat_key} to {change.new_seat_key}",
        order,
        {"difference_minor": change.difference_minor, "settlement": change.settlement},
    )


COMPLETED = "completed"
ALREADY_DONE = "already_done"
SEAT_GONE = "seat_gone"


@transaction.atomic
def complete_paid_change(change_id: UUID, now: datetime | None = None) -> str:
    """The payment link was paid: finish the swap if the new seat is still ours or free.

    Returns ``seat_gone`` when it is not; the caller then refunds the extra payment and the buyer
    keeps the old seat.

    Args:
        change_id: Primary key of the seat change.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        COMPLETED, ALREADY_DONE or SEAT_GONE.
    """
    _set_lock_timeout()
    now = now or db_now()
    change = SeatChange.objects.select_for_update().get(pk=change_id)
    if change.status == SeatChange.DONE:
        return ALREADY_DONE
    try:
        with transaction.atomic():
            _swap(change, None, now)
    except BookingError:
        return SEAT_GONE
    return COMPLETED


def expire_seat_changes(now: datetime | None = None) -> int:
    """Housekeeping: free the seats held for payment links that ran out. Returns how many.

    Args:
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Number of changes expired.
    """
    now = now or db_now()
    count = 0
    for change in SeatChange.objects.filter(status=SeatChange.WAITING, hold_expires_at__lte=now):
        with transaction.atomic():
            locked = SeatChange.objects.select_for_update().get(pk=change.pk)
            if locked.status == SeatChange.WAITING:  # pragma: no branch
                _expire(locked)
                count += 1
    return count


def expire_change(change_id: UUID) -> None:
    """End a waiting change now and free its held seat.

    Args:
        change_id: Primary key of the seat change to end.
    """
    change = SeatChange.objects.select_for_update().get(pk=change_id)
    if change.status == SeatChange.WAITING:  # pragma: no branch
        _expire(change)
