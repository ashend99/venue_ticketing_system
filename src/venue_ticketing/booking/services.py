"""The booking engine: holds, orders, finalising paid orders, and expiry.

Everything that must stay consistent happens in one database transaction. Calls to outside
systems (payment provider, email) happen after the commit.
"""

import hashlib
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID

from django.db import connection, transaction
from django.db.models import Q
from django.utils.crypto import salted_hmac

from venue_ticketing.accounts.models import User
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat
from venue_ticketing.catalog.services import db_now, price_options, sale_status
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.services import emit
from venue_ticketing.tickets.services import issue_ticket
from venue_ticketing.venues.models import Seat

from .models import Contact, Hold, HoldItem, Order, OrderItem

LOCK_TIMEOUT = "3s"
# No 0, 1, I, L or O, so a reference read over the phone is hard to mishear.
REFERENCE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
REFERENCE_LENGTH = 8


class BookingError(Exception):
    """A booking rule was broken. ``code`` is what the frontend acts on."""

    def __init__(
        self, code: str, detail: str, seat_keys: Iterable[str] = (), status: int = 400
    ) -> None:
        """Create an error carrying a code, a message and the seats involved.

        Args:
            code: Short machine-readable error code the frontend can act on.
            detail: Plain-language message for the person using the site.
            seat_keys: Keys of the seats concerned (for example "A1").
            status: HTTP status to answer with.
        """
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.seat_keys = list(seat_keys)
        self.status = status


def hash_token(token: str) -> str:
    """Tokens are stored only as hashes.

    Args:
        token: The raw token to hash.

    Returns:
        The hex SHA-256 digest of the token.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def emailed_link_token(order: Order) -> str:
    """The secret in the order link that emails carry.

    It is worked out from the server's secret key instead of being stored, so any later email can
    build the same link again. It changes when the order's stored link hash changes, which is what
    kills the old links after a buyer's email is corrected.

    Args:
        order: The order the link opens.

    Returns:
        A signature only this server can produce.
    """
    value = f"{order.pk}:{order.link_token_hash}"
    return salted_hmac("order-link", value, algorithm="sha256").hexdigest()


def _set_lock_timeout() -> None:
    """A stuck request gives up after a few seconds instead of waiting for ever."""
    with connection.cursor() as cursor:
        cursor.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")


def seat_is_free(row: OccurrenceSeat, now: datetime) -> bool:
    """Free to hold: available, or held with an expiry already in the past.

    Args:
        row: The seat row of this showing (OccurrenceSeat) being checked or changed.
        now: The moment to judge a hold's expiry against.

    Returns:
        True when the seat can be held.
    """
    if row.status == OccurrenceSeat.AVAILABLE:
        return True
    return (
        row.status == OccurrenceSeat.HELD and row.held_until is not None and row.held_until <= now
    )


def _clear(row: OccurrenceSeat) -> None:
    """Put a seat back to available and drop its hold fields.

    Args:
        row: The seat row of this showing (OccurrenceSeat) being checked or changed.
    """
    row.status = OccurrenceSeat.AVAILABLE
    row.hold_id = None
    row.held_until = None


# ---- quote ------------------------------------------------------------------------------------


@dataclass
class Quote:
    """An exact price for chosen seats. Nothing is saved."""

    items: list[dict[str, Any]] = field(default_factory=list)
    total_minor: int = 0


def _priced(
    row: OccurrenceSeat, chosen: UUID | None, options: dict[Any, list[dict[str, Any]]]
) -> tuple[UUID | None, str, int]:
    """Work out the price option and price for one seat.

    Args:
        row: The seat as it stands for this showing.
        chosen: The price option the buyer picked for it, or None for the section's default.
        options: The showing's price options by section, from ``price_options``.

    Returns:
        The chosen option's ID (None for the default), its name and its price in minor units.
    """
    if chosen is None:
        return None, row.tier.name, row.price_minor
    for option in options.get(row.seat.section_id, []):
        if option["tier_id"] == chosen:
            return chosen, option["name"], option["price_minor"]
    raise BookingError(
        "price_invalid", "That price is not offered for this seat.", [row.seat.seat_key]
    )


def quote(
    occurrence: Occurrence, seat_keys: list[str], tiers: dict[str, UUID] | None = None
) -> Quote:
    """The price of these seats, using the same prices a hold would lock.

    Args:
        occurrence: The showing (occurrence) concerned.
        seat_keys: Keys of the seats concerned (for example "A1").
        tiers: Optional map of seat key to the price option chosen for it.

    Returns:
        A quote with each seat's price and the total.
    """
    if len(set(seat_keys)) != len(seat_keys):
        raise BookingError("duplicate_seats", "A seat was chosen twice.")
    rows = OccurrenceSeat.objects.filter(
        occurrence=occurrence, seat__seat_key__in=seat_keys
    ).select_related("seat", "tier")
    options = price_options(occurrence)
    found = {row.seat.seat_key: row for row in rows}
    missing = [key for key in seat_keys if key not in found]
    if missing:
        raise BookingError("seat_unavailable", "Some seats do not exist.", missing, 409)
    result = Quote()
    for key in seat_keys:
        _, name, price = _priced(found[key], (tiers or {}).get(key), options)
        result.items.append({"seat_key": key, "tier": name, "price_minor": price})
        result.total_minor += price
    return result


# ---- holds ------------------------------------------------------------------------------------


def _release_locked(hold: Hold) -> None:
    """Free the seats of a hold and mark the hold released.

    Args:
        hold: The active hold to release (caller already holds the row lock).
    """
    OccurrenceSeat.objects.filter(hold_id=hold.pk, status=OccurrenceSeat.HELD).update(
        status=OccurrenceSeat.AVAILABLE, hold_id=None, held_until=None
    )
    hold.status = Hold.RELEASED
    hold.save(update_fields=["status", "updated_at"])


@transaction.atomic
def create_hold(
    guest_id: UUID,
    occurrence_id: UUID,
    seat_keys: list[str],
    now: datetime | None = None,
    *,
    staff: bool = False,
    tiers: dict[str, UUID] | None = None,
) -> Hold:
    """Hold seats for a guest: all or nothing, and a new hold replaces the guest's old one.

    Seats the guest is already holding for this showing cannot be held a second time. That only
    happens from another window, and replacing the first hold would make it fail at payment.

    A staff hold (desk or phone sale) uses the staff limits and may start when staff sales open,
    which can be before the public opening time.

    Args:
        guest_id: ID from the buyer's anonymous guest cookie, or the staff member's ID.
        occurrence_id: Primary key of the showing (occurrence).
        seat_keys: Keys of the seats concerned (for example "A1").
        now: Current time; passed in by tests, otherwise read from the database clock.
        staff: True for a desk or phone sale, which uses the staff limits and opening time.
        tiers: Optional map of seat key to the price option chosen for it; seats not listed use
            the section's default.

    Returns:
        The new active hold.
    """
    _set_lock_timeout()
    now = now or db_now()
    settings = TenantSettings.load()
    if not seat_keys:
        raise BookingError("no_seats", "Choose at least one seat.")
    if len(set(seat_keys)) != len(seat_keys):
        raise BookingError("duplicate_seats", "A seat was chosen twice.")
    most = settings.staff_hold_max_seats if staff else settings.max_seats_per_hold
    if len(seat_keys) > most:
        raise BookingError("too_many_seats", f"You can hold at most {most} seats at once.")
    occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
    if occurrence is None or sale_status(occurrence, now, staff) != "on_sale":
        raise BookingError("event_not_on_sale", "This date is not on sale.", status=409)

    old = Hold.objects.select_for_update().filter(guest_id=guest_id, status=Hold.ACTIVE).first()
    # Lock the old hold's seats and the requested seats together, in one fixed order, so two
    # overlapping requests can never wait on each other in a circle.
    wanted = Q(occurrence=occurrence, seat__seat_key__in=seat_keys)
    if old is not None:
        wanted |= Q(hold_id=old.pk)
    locked = list(
        OccurrenceSeat.objects.select_for_update(of=("self",))
        .select_related("seat", "tier")
        .filter(wanted)
        .order_by("id")
    )
    if old is not None and old.expires_at > now and old.occurrence_id == occurrence.pk:
        mine = set(old.items.values_list("seat_key", flat=True))
        again = [key for key in seat_keys if key in mine]
        if again:
            raise BookingError(
                "already_holding", "You are already holding these seats.", again, 409
            )
    if old is not None:
        _release_locked(old)
        for row in locked:
            if row.hold_id == old.pk and row.status == OccurrenceSeat.HELD:
                _clear(row)

    by_key = {row.seat.seat_key: row for row in locked if row.occurrence_id == occurrence.pk}
    failing = [
        key
        for key in seat_keys
        if key not in by_key
        or not seat_is_free(by_key[key], now)
        or by_key[key].seat.service_status != Seat.IN_SERVICE
    ]
    if failing:
        # Raising leaves the transaction, which rolls back the old hold's release too.
        raise BookingError("seat_unavailable", "Some seats are no longer available.", failing, 409)

    minutes = settings.staff_hold_minutes if staff else settings.hold_minutes
    expires = now + timedelta(minutes=minutes)
    # Holds that lapsed on these seats are marked expired in the same transaction.
    lapsed = {by_key[k].hold_id for k in seat_keys if by_key[k].hold_id is not None}
    Hold.objects.filter(pk__in=lapsed, status=Hold.ACTIVE).update(status=Hold.EXPIRED)
    hold = Hold.objects.create(
        guest_id=guest_id, occurrence=occurrence, status=Hold.ACTIVE, expires_at=expires
    )
    options = price_options(occurrence)
    items = []
    for key in seat_keys:
        row = by_key[key]
        # Prices are worked out before the seat is marked held, so a bad choice changes nothing.
        tier_id, _, price = _priced(row, (tiers or {}).get(key), options)
        row.status = OccurrenceSeat.HELD
        row.hold_id = hold.pk
        row.held_until = expires
        row.save(update_fields=["status", "hold_id", "held_until", "updated_at"])
        items.append(
            HoldItem(
                hold=hold, occurrence_seat=row, seat_key=key, price_minor=price, tier_id=tier_id
            )
        )
    HoldItem.objects.bulk_create(items)
    return hold


def active_hold(guest_id: UUID, now: datetime | None = None) -> Hold | None:
    """The guest's hold, if it is still running.

    Args:
        guest_id: ID from the buyer's anonymous guest cookie.
        now: The moment to judge expiry against.

    Returns:
        The guest's running hold, or None.
    """
    now = now or db_now()
    return Hold.objects.filter(guest_id=guest_id, status=Hold.ACTIVE, expires_at__gt=now).first()


@transaction.atomic
def release_hold(hold_id: UUID, guest_id: UUID) -> None:
    """Give the seats back early. Only the guest who holds them can.

    Args:
        hold_id: Primary key of the hold to release.
        guest_id: ID of the guest who owns it; anyone else is refused.
    """
    _set_lock_timeout()
    hold = Hold.objects.select_for_update().filter(pk=hold_id, guest_id=guest_id).first()
    if hold is None:
        raise BookingError("not_your_hold", "This hold is not yours.", status=403)
    if hold.status == Hold.ACTIVE:
        _release_locked(hold)


# ---- orders -----------------------------------------------------------------------------------


def _new_reference() -> str:
    """Make a short random reference that is not taken yet.

    Returns:
        A reference code not used by any other order.
    """
    while True:
        code = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))
        if not Order.objects.filter(reference=code).exists():  # pragma: no branch
            return code


@transaction.atomic
def create_order(
    guest_id: UUID,
    hold_id: UUID,
    email: str | None,
    name: str,
    terms_accepted: bool,
    marketing_consent: bool = False,
    now: datetime | None = None,
    *,
    staff: User | None = None,
    channel: str = Order.WEBSITE,
    reason: str = "",
) -> tuple[Order, str]:
    """Turn a hold into an order. No outside calls. Returns the order and its link token.

    A staff sale needs no terms box and may have no email (printed tickets only).

    Args:
        guest_id: ID from the buyer's anonymous guest cookie, or the staff hold's owner.
        hold_id: Primary key of the hold.
        email: Buyer's email address; empty or None for a desk sale without one.
        name: Buyer's name, may be empty.
        terms_accepted: Whether the buyer ticked the terms box (ignored for staff sales).
        marketing_consent: Whether the buyer agreed to marketing email.
        now: Current time; passed in by tests, otherwise read from the database clock.
        staff: The staff user making a desk, phone, reservation or free sale; None online.
        channel: Where the order came from (website, desk, phone, reservation or free).
        reason: Why, for free tickets and changed prices.

    Returns:
        The new order and its plain access token (only its hash is stored).
    """
    _set_lock_timeout()
    now = now or db_now()
    settings = TenantSettings.load()
    if staff is None and not terms_accepted:
        raise BookingError("terms_required", "Please accept the terms to continue.")
    hold = (
        Hold.objects.select_for_update()
        .select_related("occurrence")
        .filter(pk=hold_id, guest_id=guest_id)
        .first()
    )
    if hold is None:
        raise BookingError("not_your_hold", "This hold is not yours.", status=403)
    if hold.status != Hold.ACTIVE or hold.expires_at <= now:
        raise BookingError(
            "hold_expired", "Your seats were released. Please choose again.", status=409
        )
    if sale_status(hold.occurrence, now, staff is not None) != "on_sale":
        raise BookingError("event_not_on_sale", "This date is not on sale.", status=409)

    hold_items = list(hold.items.select_related("occurrence_seat__seat", "tier"))
    rows = {
        row.pk: row
        for row in OccurrenceSeat.objects.select_for_update(of=("self",))
        .select_related("seat")
        .filter(pk__in=[i.occurrence_seat_id for i in hold_items])
        .order_by("id")
    }
    failing = [
        item.seat_key
        for item in hold_items
        if rows[item.occurrence_seat_id].status != OccurrenceSeat.HELD
        or rows[item.occurrence_seat_id].hold_id != hold.pk
        or rows[item.occurrence_seat_id].seat.service_status != Seat.IN_SERVICE
    ]
    if failing:
        raise BookingError("seat_unavailable", "Some seats can no longer be sold.", failing, 409)

    address = (email or "").strip().lower()
    contact = None
    if address:
        contact, _ = Contact.objects.get_or_create(email=address)
        if name.strip() and contact.name != name.strip():
            contact.name = name.strip()
            contact.save(update_fields=["name", "updated_at"])

    token = secrets.token_urlsafe(32)
    # The hold is extended once, to cover the payment window.
    expires = now + timedelta(minutes=settings.payment_window_minutes)
    order = Order.objects.create(
        reference=_new_reference(),
        occurrence=hold.occurrence,
        contact=contact,
        holder_name=name.strip(),
        channel=channel,
        created_by=staff,
        reason=reason,
        guest_id=guest_id,
        hold=hold,
        currency_code=settings.currency_code,
        total_minor=sum(item.price_minor for item in hold_items),
        link_token_hash=hash_token(token),
        terms_version=settings.terms_version,
        marketing_consent=marketing_consent,
        expires_at=expires,
        # The cancellation rules in force today stay with this order for good.
        cancellation_rules=(
            settings.site_cancellation_rules
            if staff is None and settings.site_cancellation_enabled
            else None
        ),
    )
    OrderItem.objects.bulk_create(
        [
            OrderItem(
                order=order,
                occurrence_seat=rows[item.occurrence_seat_id],
                seat_key=item.seat_key,
                tier_name=(item.tier or rows[item.occurrence_seat_id].tier).name,
                price_minor=item.price_minor,
            )
            for item in hold_items
        ]
    )
    OccurrenceSeat.objects.filter(pk__in=rows).update(held_until=expires)
    hold.status = Hold.CONVERTED
    hold.expires_at = expires
    hold.save(update_fields=["status", "expires_at", "updated_at"])
    return order, token


# ---- finalising -------------------------------------------------------------------------------

PAID_NOW = "paid"
ALREADY_PAID = "already_paid"
SEATS_GONE = "seats_gone"


def _queue_confirmation(order_id: str) -> None:
    """Start the ticket email job for a paid order.

    Args:
        order_id: Primary key of the order, as text.
    """
    from . import tasks  # imported here because the tasks module imports this one

    tasks.queue_confirmation(order_id)


@transaction.atomic
def finalise_paid_order(order_id: UUID, now: datetime | None = None) -> str:
    """Mark an order paid and its seats sold, create tickets, and write the ``order.paid`` event.

    The ticket email is queued once the sale has committed.

    Late-payment rule: if the seats are still held by this order, or are free and in service, they
    are sold even if the hold technically expired. Otherwise nothing is sold and the caller refunds
    the buyer. Safe to call twice.

    Args:
        order_id: Primary key of the order.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        PAID_NOW, ALREADY_PAID or SEATS_GONE; on SEATS_GONE nothing is sold and the caller
        refunds.
    """
    _set_lock_timeout()
    now = now or db_now()
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status == Order.PAID:
        return ALREADY_PAID
    if order.status == Order.REFUNDED:
        return SEATS_GONE
    if order.occurrence.status in (Occurrence.CANCELLED, Occurrence.POSTPONED):
        # Paid after the showing was cancelled or postponed: nothing is sold, the buyer is refunded.
        order.status = Order.REFUNDED
        order.save(update_fields=["status", "updated_at"])
        return SEATS_GONE
    items = list(order.items.all())
    rows = {
        row.pk: row
        for row in OccurrenceSeat.objects.select_for_update(of=("self",))
        .select_related("seat")
        .filter(pk__in=[i.occurrence_seat_id for i in items])
        .order_by("id")
    }

    def sellable(row: OccurrenceSeat) -> bool:
        """Say whether one seat of the order can still be sold.

        Args:
            row: The seat row of the showing to check.

        Returns:
            True when the order may still take this seat.
        """
        if row.status == OccurrenceSeat.HELD and row.hold_id == order.hold_id:
            return True
        return seat_is_free(row, now) and row.seat.service_status == Seat.IN_SERVICE

    if not all(sellable(rows[item.occurrence_seat_id]) for item in items):
        order.status = Order.REFUNDED
        order.save(update_fields=["status", "updated_at"])
        return SEATS_GONE

    for item in items:
        row = rows[item.occurrence_seat_id]
        row.status = OccurrenceSeat.SOLD
        row.order_item_id = item.pk
        row.hold_id = None
        row.held_until = None
        row.save(update_fields=["status", "order_item_id", "hold_id", "held_until", "updated_at"])
        issue_ticket(item, order.occurrence, now)
    order.status = Order.PAID
    order.paid_at = now
    order.save(update_fields=["status", "paid_at", "updated_at"])
    if order.hold_id is not None:  # pragma: no branch
        Hold.objects.filter(id=order.hold_id).update(status=Hold.CONVERTED)
    emit(
        "order.paid",
        {
            "order_id": str(order.pk),
            "total_minor": order.total_minor,
            "channel": order.channel,
        },
    )
    # robust: the sale is already committed, so an email problem must not fail the request.
    transaction.on_commit(partial(_queue_confirmation, str(order.pk)), robust=True)
    return PAID_NOW


# ---- expiry (housekeeping; availability never depends on it) -----------------------------------


def expire_orders(now: datetime | None = None) -> int:
    """Expire unpaid orders past their payment window and free their seats.

    Args:
        now: The moment to judge payment windows against.

    Returns:
        Number of orders expired.
    """
    now = now or db_now()
    count = 0
    for order_id in list(
        Order.objects.filter(status=Order.PENDING, expires_at__lte=now).values_list("pk", flat=True)
    ):
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order_id)
            if order.status != Order.PENDING:
                continue  # pragma: no cover - a payment got in first
            order.status = Order.EXPIRED
            order.save(update_fields=["status", "updated_at"])
            OccurrenceSeat.objects.filter(hold_id=order.hold_id, status=OccurrenceSeat.HELD).update(
                status=OccurrenceSeat.AVAILABLE, hold_id=None, held_until=None
            )
            if order.hold_id is not None:  # pragma: no branch
                Hold.objects.filter(id=order.hold_id).update(status=Hold.EXPIRED)
            count += 1
    return count


def expire_holds(now: datetime | None = None) -> int:
    """Tidy up active holds whose time has run out. Housekeeping only.

    Args:
        now: The moment to judge expiry against.

    Returns:
        Number of holds tidied up.
    """
    now = now or db_now()
    count = 0
    for hold in Hold.objects.filter(status=Hold.ACTIVE, expires_at__lte=now):
        with transaction.atomic():
            hold = Hold.objects.select_for_update().get(pk=hold.pk)
            if hold.status != Hold.ACTIVE:  # pragma: no cover - released in between
                continue
            OccurrenceSeat.objects.filter(hold_id=hold.pk, status=OccurrenceSeat.HELD).update(
                status=OccurrenceSeat.AVAILABLE, hold_id=None, held_until=None
            )
            hold.status = Hold.EXPIRED
            hold.save(update_fields=["status", "updated_at"])
            count += 1
    return count
