"""Desk and phone sales, free tickets, converting reservations, and printed tickets.

Staff sell at the desk without the buyer website. A staff hold belongs to the staff member and uses
the staff limits. A sale turns that hold into an order and settles it in one transaction, so a
desk payment is recorded once. No approval is needed for a plain sale, because it must be instant
while a buyer waits. Free tickets and a changed price have their own permissions, checked by the
caller before it calls in here.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import F

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat, ReservationSeat
from venue_ticketing.catalog.services import db_now, sale_status
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import services as payments
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.services import issue_ticket, void_tickets

from . import reservations
from .models import Hold, HoldItem, Order, OrderItem
from .services import (
    BookingError,
    _set_lock_timeout,
    create_hold,
    create_order,
    finalise_paid_order,
)

CASH = "cash"
CARD_MACHINE = "card_machine"
LINK = "link"
FREE = "free"
METHODS = (CASH, CARD_MACHINE, LINK, FREE)


@dataclass
class Sale:
    """The result of a desk, phone, reservation or free sale."""

    order: Order
    token: str
    # "paid" when settled at once, "link_pending" when a payment link must still be made.
    state: str


def staff_hold(
    user: User,
    occurrence_id: UUID,
    seat_keys: list[str],
    now: datetime | None = None,
    tiers: dict[str, UUID] | None = None,
) -> Hold:
    """Hold seats for a staff member while a buyer decides. Replaces their earlier hold.

    Args:
        user: The staff member the hold belongs to.
        occurrence_id: Primary key of the showing.
        seat_keys: Keys of the seats to hold.
        now: Current time; passed in by tests, otherwise read from the database clock.
        tiers: Optional map of seat key to the price option chosen for it.

    Returns:
        The new hold, using the staff time and seat limits.
    """
    return create_hold(user.pk, occurrence_id, seat_keys, now, staff=True, tiers=tiers)


def _check_method(method: str, channel: str, reference: str, name: str, reason: str) -> None:
    """Refuse a sale whose payment details are missing.

    Args:
        method: How it is paid: cash, card_machine, link or free.
        channel: Where it came from: desk or phone.
        reference: Card machine slip number; needed for a card machine payment.
        name: Who the tickets are for; needed for free tickets.
        reason: Why; needed for free tickets.
    """
    if method not in METHODS:
        raise BookingError("method_invalid", "Choose cash, card machine, payment link or free.")
    if channel not in (Order.DESK, Order.PHONE):
        raise BookingError("channel_invalid", "A sale is made at the desk or by phone.")
    if method == CARD_MACHINE and not reference.strip():
        raise BookingError("reference_required", "Enter the card machine reference.")
    if method == FREE and not (name.strip() and reason.strip()):
        raise BookingError("reason_required", "Free tickets need the holder's name and a reason.")


def _apply_prices(
    hold: Hold, method: str, prices: dict[str, int] | None, reason: str
) -> dict[str, tuple[int, int]]:
    """Change the prices locked on a hold, for free tickets or an agreed different price.

    Args:
        hold: The staff hold being sold.
        method: How it is paid; "free" sets every price to zero.
        prices: Map of seat key to the price to charge, in minor units; None keeps standard prices.
        reason: Why the price differs; needed whenever a price changes.

    Returns:
        A map of seat key to (standard price, price charged) for the seats that changed.
    """
    items = list(hold.items.all())
    wanted = {item.seat_key: 0 for item in items} if method == FREE else dict(prices or {})
    if not wanted:
        return {}
    unknown = [key for key in wanted if key not in {i.seat_key for i in items}]
    if unknown:
        raise BookingError("seat_unavailable", "Those seats are not in this hold.", unknown, 409)
    if any(price < 0 for price in wanted.values()):
        raise BookingError("price_invalid", "A price cannot be negative.")
    if method != FREE and not reason.strip():
        raise BookingError("reason_required", "A different price needs a reason.")
    changed: dict[str, tuple[int, int]] = {}
    for item in items:
        if item.seat_key in wanted and wanted[item.seat_key] != item.price_minor:
            changed[item.seat_key] = (item.price_minor, wanted[item.seat_key])
            item.price_minor = wanted[item.seat_key]
            item.save(update_fields=["price_minor", "updated_at"])
    return changed


def _settle(
    user: User, order: Order, token: str, method: str, reference: str, now: datetime
) -> Sale:
    """Take payment for a new staff order: cash or card machine now, or leave it for a link.

    Args:
        user: The staff member taking the payment.
        order: The new, unpaid order.
        token: The order's plain access token.
        method: How it is paid: cash, card_machine, link or free.
        reference: Card machine slip or cash note.
        now: Current time.

    Returns:
        The sale, paid at once unless a payment link is still to be made.
    """
    if method == LINK:
        return Sale(order, token, "link_pending")
    if method in (CASH, CARD_MACHINE) and order.total_minor > 0:
        payments.record_desk_payment(order, method, reference, user)
    # A zero total (free tickets, or a zero-price seat) needs no payment at all.
    finalise_paid_order(order.pk, now)
    order.refresh_from_db()
    return Sale(order, token, "paid")


@transaction.atomic
def complete_sale(
    user: User,
    hold_id: UUID,
    *,
    method: str,
    channel: str = Order.DESK,
    email: str | None = None,
    name: str = "",
    reference: str = "",
    reason: str = "",
    prices: dict[str, int] | None = None,
    now: datetime | None = None,
) -> Sale:
    """Sell the seats of the staff member's hold at the desk or by phone.

    Args:
        user: The staff member selling; the hold must be theirs.
        hold_id: Primary key of their staff hold.
        method: How it is paid: cash, card_machine, link or free.
        channel: Where it came from: desk or phone.
        email: The buyer's email, or None to take printed tickets and no email.
        name: The buyer's name; required for free tickets.
        reference: Card machine slip number, or a cash note.
        reason: Why, for free tickets or a different price.
        prices: Map of seat key to a different price in minor units, or None for standard prices.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The finished sale.
    """
    _set_lock_timeout()
    now = now or db_now()
    _check_method(method, channel, reference, name, reason)
    hold = Hold.objects.select_for_update().filter(pk=hold_id, guest_id=user.pk).first()
    if hold is None:
        raise BookingError("not_your_hold", "This hold is not yours.", status=403)
    changed = _apply_prices(hold, method, prices, reason)
    order, token = create_order(
        user.pk,
        hold_id,
        email,
        name,
        True,
        now=now,
        staff=user,
        channel=Order.FREE if method == FREE else channel,
        reason=reason.strip(),
    )
    sale = _settle(user, order, token, method, reference, now)
    _audit(user, sale.order, method, changed)
    return sale


def _audit(user: User, order: Order, method: str, changed: dict[str, tuple[int, int]]) -> None:
    """Record a staff sale, and a free or re-priced one separately.

    Args:
        user: The staff member selling.
        order: The new order.
        method: How it was paid.
        changed: Seats whose price changed, as (standard, charged).
    """
    record(
        user,
        "order.sold",
        f"Sold order {order.reference} ({order.channel}, {method})",
        order,
        {"total_minor": order.total_minor, "method": method},
    )
    if method == FREE:
        record(
            user,
            "order.complimentary",
            f"Gave free tickets on order {order.reference}: {order.reason}",
            order,
        )
    elif changed:
        record(
            user,
            "order.discount",
            f"Changed prices on order {order.reference}: {order.reason}",
            order,
            {key: {"standard": a, "charged": b} for key, (a, b) in changed.items()},
        )


@transaction.atomic
def convert_reservation(
    user: User,
    reservation_id: UUID,
    *,
    method: str,
    seat_keys: list[str] | None = None,
    email: str | None = None,
    name: str = "",
    reference: str = "",
    reason: str = "",
    prices: dict[str, int] | None = None,
    now: datetime | None = None,
) -> Sale:
    """Turn the seats of a reservation into an order: paid tickets, or free tickets.

    A second attempt for seats already converted finds nothing left and is refused, so one
    reservation never makes two sets of tickets.

    Args:
        user: The staff member converting.
        reservation_id: Primary key of the active reservation.
        method: How it is paid: cash, card_machine, link or free.
        seat_keys: The seats to convert; None converts every seat still kept.
        email: The holder's email, or None for printed tickets only.
        name: The holder's name; defaults to the reservation's holder.
        reference: Card machine slip number, or a cash note.
        reason: Why, for free tickets or a different price.
        prices: Map of seat key to a different price in minor units, or None for standard prices.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The finished sale.
    """
    _set_lock_timeout()
    now = now or db_now()
    reservation = reservations.lock_active(reservation_id)
    holder = name.strip() or reservation.holder_name
    _check_method(method, Order.DESK, reference, holder, reason)
    occurrence = reservations._locked_occurrence(reservation.occurrence_id)
    if occurrence.status == Occurrence.DRAFT:
        raise BookingError("not_published", "Publish the date before converting.", status=409)
    if sale_status(occurrence, now, True) != "on_sale":
        raise BookingError("event_not_on_sale", "This date is not on sale.", status=409)
    kept = reservations.active_seats(reservation)
    if seat_keys is not None:
        unknown = [key for key in seat_keys if key not in {s.seat_key for s in kept}]
        if unknown:
            raise BookingError("seat_unavailable", "Those seats are not reserved.", unknown, 409)
        kept = [s for s in kept if s.seat_key in seat_keys]
    if not kept:
        raise BookingError("nothing_to_convert", "There are no reserved seats left.", status=409)

    rows = list(
        OccurrenceSeat.objects.select_for_update(of=("self",))
        .select_related("seat")
        .filter(reservation_id=reservation.pk, seat_id__in=[s.seat_id for s in kept])
        .order_by("id")
    )
    if len(rows) != len(kept):  # pragma: no cover - a reserved seat always has its row
        raise BookingError("seat_unavailable", "Some seats are not reserved.", status=409)
    settings = TenantSettings.load()
    expires = now + timedelta(minutes=settings.payment_window_minutes)
    # The seats pass through a hold of their own, so the ordinary order and payment steps apply.
    hold = Hold.objects.create(
        guest_id=reservation.pk, occurrence=occurrence, status=Hold.ACTIVE, expires_at=expires
    )
    HoldItem.objects.bulk_create(
        [
            HoldItem(
                hold=hold,
                occurrence_seat=row,
                seat_key=row.seat.seat_key,
                price_minor=row.price_minor,
            )
            for row in rows
        ]
    )
    for row in rows:
        row.status = OccurrenceSeat.HELD
        row.hold_id = hold.pk
        row.held_until = expires
        row.reservation_id = None
        row.save(update_fields=["status", "hold_id", "held_until", "reservation_id", "updated_at"])
    reservations.end_seats(reservation, kept, ReservationSeat.CONVERTED, now)
    changed = _apply_prices(hold, method, prices, reason)
    order, token = create_order(
        reservation.pk,
        hold.pk,
        email,
        holder,
        True,
        now=now,
        staff=user,
        channel=Order.FREE if method == FREE else Order.RESERVATION,
        reason=reason.strip(),
    )
    sale = _settle(user, order, token, method, reference, now)
    record(
        user,
        "reservation.converted",
        f"Converted {len(kept)} seat(s) of {reservation.holder_name} to order {order.reference}",
        reservation,
        {"order": order.reference, "seats": [s.seat_key for s in kept]},
    )
    _audit(user, sale.order, method, changed)
    return sale


# ---- printed tickets --------------------------------------------------------------------------


def _printable(order: Order) -> list[Ticket]:
    """The valid tickets of an order's seats that are still the buyer's.

    Args:
        order: The paid order.

    Returns:
        Its valid tickets, in seat order.
    """
    items = OrderItem.objects.filter(order=order, cancelled_at__isnull=True)
    return list(
        Ticket.objects.select_for_update()
        .filter(order_item__in=items, status=Ticket.VALID)
        .order_by("order_item__occurrence_seat__seat__sort_order", "seat_key")
    )


@transaction.atomic
def print_tickets(
    user: User, order_id: UUID, reissue: bool = False, now: datetime | None = None
) -> dict[str, Any]:
    """Prepare an order's tickets for the browser's print dialog, and count the print.

    A reprint is allowed and counted. A reissue first voids the old tickets, so the old paper
    stops working at the door, and prints new ones with new codes.

    Args:
        user: The staff member printing (recorded in the audit log).
        order_id: Primary key of the paid order.
        reissue: True to void the old codes and print new ones.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        A dict with the paper size, whether this is a reprint, the showing and the tickets.
    """
    now = now or db_now()
    order = (
        Order.objects.select_for_update(of=("self",))
        .select_related("occurrence__event", "occurrence__room__location")
        .filter(pk=order_id)
        .first()
    )
    if order is None:
        raise BookingError("order_not_found", "We could not find that order.", status=404)
    if order.status != Order.PAID:
        raise BookingError("order_not_paid", "Tickets print once the order is paid.", status=409)
    tickets = _printable(order)
    if not tickets:
        raise BookingError("nothing_to_print", "This order has no valid tickets.", status=409)
    if reissue:
        for ticket in tickets:
            void_tickets(ticket.order_item)
        tickets = [issue_ticket(t.order_item, order.occurrence, now) for t in tickets]
    reprint = any(t.print_count > 0 for t in tickets)
    Ticket.objects.filter(pk__in=[t.pk for t in tickets]).update(
        print_count=F("print_count") + 1, last_printed_at=now
    )
    record(
        user,
        "ticket.reissued" if reissue else ("ticket.reprinted" if reprint else "ticket.printed"),
        f"Printed the tickets of order {order.reference}" + (" with new codes" if reissue else ""),
        order,
        {"seats": [t.seat_key for t in tickets]},
    )
    occurrence = order.occurrence
    prices = {i.seat_key: i for i in order.items.all()}
    tenant = TenantSettings.load()
    return {
        "order_id": str(order.pk),
        "reference": order.reference,
        "paper_size": tenant.ticket_paper_size,
        "reprint": reprint,
        "reissued": reissue,
        "event": occurrence.event.name,
        "room": occurrence.room.name,
        "location": occurrence.room.location.name,
        "starts_at": occurrence.starts_at,
        "tickets": [
            {
                "id": str(t.pk),
                "seat_key": t.seat_key,
                "tier": prices[t.seat_key].tier_name,
                "price_display": tenant.format_amount(prices[t.seat_key].price_minor),
                "print_count": t.print_count + 1,
            }
            for t in tickets
        ],
    }
