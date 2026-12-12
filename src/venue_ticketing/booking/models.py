"""Holds, orders and buyer contacts."""

from django.db import models
from django.db.models import Q

from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat
from venue_ticketing.core.models import BaseModel


class Contact(BaseModel):
    """Who an order is for: a normalised email and the latest name given. No account."""

    email = models.EmailField(unique=True)
    name = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return self.email


class Hold(BaseModel):
    """A short reservation of seats for one guest while they check out.

    Expiry is judged by the database clock, whenever seats are read. The background job that
    tidies old rows is housekeeping only.
    """

    ACTIVE = "active"
    CONVERTED = "converted"
    RELEASED = "released"
    EXPIRED = "expired"
    STATUSES = [
        (ACTIVE, "Active"),
        (CONVERTED, "Converted to an order"),
        (RELEASED, "Released"),
        (EXPIRED, "Expired"),
    ]

    guest_id = models.UUIDField(db_index=True)
    occurrence = models.ForeignKey(Occurrence, on_delete=models.PROTECT, related_name="holds")
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE, db_index=True)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            # One active hold per guest, enforced by the database.
            models.UniqueConstraint(
                fields=["guest_id"], condition=Q(status="active"), name="one_active_hold_per_guest"
            )
        ]


class HoldItem(BaseModel):
    """One held seat with the price locked when the hold was made."""

    hold = models.ForeignKey(Hold, on_delete=models.CASCADE, related_name="items")
    occurrence_seat = models.ForeignKey(OccurrenceSeat, on_delete=models.PROTECT, related_name="+")
    seat_key = models.CharField(max_length=64)
    price_minor = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["hold", "occurrence_seat"], name="seat_once_per_hold")
        ]


class Order(BaseModel):
    """A buyer's order. Only a verified payment (or a zero total) makes it paid."""

    PENDING = "pending"
    PAID = "paid"
    EXPIRED = "expired"
    REFUNDED = "refunded"  # paid too late and the seats were gone: money returned
    STATUSES = [
        (PENDING, "Waiting for payment"),
        (PAID, "Paid"),
        (EXPIRED, "Expired"),
        (REFUNDED, "Refunded"),
    ]

    # A short code that can be read out over the phone.
    reference = models.CharField(max_length=10, unique=True)
    occurrence = models.ForeignKey(Occurrence, on_delete=models.PROTECT, related_name="orders")
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="orders")
    guest_id = models.UUIDField(null=True, blank=True, db_index=True)
    hold = models.ForeignKey(
        Hold, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING, db_index=True)
    currency_code = models.CharField(max_length=3)
    total_minor = models.PositiveIntegerField()
    # The order link: stored only as a hash.
    link_token_hash = models.CharField(max_length=64, db_index=True)
    terms_version = models.CharField(max_length=20)
    marketing_consent = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    confirmation_sent_at = models.DateTimeField(null=True, blank=True)
    payment_attempts = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.reference


class OrderItem(BaseModel):
    """One seat of an order, with the price copied from the hold. Never recalculated."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    occurrence_seat = models.ForeignKey(OccurrenceSeat, on_delete=models.PROTECT, related_name="+")
    seat_key = models.CharField(max_length=64)
    tier_name = models.CharField(max_length=100)
    price_minor = models.PositiveIntegerField()


class IdempotencyRecord(BaseModel):
    """The first answer to a request with an Idempotency-Key, so a retry gets the same answer."""

    scope = models.CharField(max_length=200)
    key = models.CharField(max_length=100)
    status_code = models.PositiveIntegerField()
    body = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scope", "key"], name="one_answer_per_key")]


class TicketListLink(BaseModel):
    """A one-time link that opens the list of orders for one email (find my tickets)."""

    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)


class SeatChange(BaseModel):
    """A staff-made change of one seat of a paid order to another seat.

    The buyer keeps the old seat and ticket until the swap completes. A change waiting for a
    payment link holds the new seat for a limited time; if that runs out, the buyer simply keeps
    the old seat.
    """

    WAITING = "waiting_for_payment"
    DONE = "done"
    EXPIRED = "expired"
    STATUSES = [(WAITING, "Waiting for payment"), (DONE, "Done"), (EXPIRED, "Expired")]

    # How the price difference was settled.
    NONE = "none"  # same price
    DESK = "desk"  # collected at the desk; reference saved
    LINK = "link"  # paid online through a payment link
    WAIVED = "waived"  # staff waived a higher price
    REFUND_DUE = "refund_due"  # cheaper seat: refunding is a separate, permitted action
    SETTLEMENTS = [
        (NONE, "Nothing to settle"),
        (DESK, "Collected at the desk"),
        (LINK, "Payment link"),
        (WAIVED, "Waived"),
        (REFUND_DUE, "Refund due"),
    ]

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="seat_changes")
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, related_name="+")
    old_seat_key = models.CharField(max_length=64)
    new_occurrence_seat = models.ForeignKey(
        OccurrenceSeat, on_delete=models.PROTECT, related_name="+"
    )
    new_seat_key = models.CharField(max_length=64)
    new_tier_name = models.CharField(max_length=100)
    new_price_minor = models.PositiveIntegerField()
    difference_minor = models.IntegerField()  # new price minus old price
    status = models.CharField(max_length=24, choices=STATUSES, default=WAITING, db_index=True)
    settlement = models.CharField(max_length=12, choices=SETTLEMENTS, default=NONE)
    reference = models.CharField(max_length=120, blank=True)  # desk cash or card machine reference
    hold_expires_at = models.DateTimeField()
    done_at = models.DateTimeField(null=True, blank=True)
    staff = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="+"
    )
