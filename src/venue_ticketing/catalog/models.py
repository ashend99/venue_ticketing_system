"""Events, price tiers and occurrences (one showing at a date and time)."""

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeBoundary, RangeOperators
from django.db import models
from django.db.models import Func, Q

from venue_ticketing.core.models import BaseModel
from venue_ticketing.venues.models import Layout, Room, Seat, Section


class TsTzRange(Func):
    """PostgreSQL's ``tstzrange(a, b)`` so a constraint can compare time spans."""

    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


class Event(BaseModel):
    """What is being shown. Each date and time is an occurrence."""

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    image_url = models.URLField(blank=True)
    # A trailer or other promo video buyers can watch. The YouTube link plays in YouTube's own
    # player; the video file can also be drawn on the screen of the 3D view. The database keeps
    # a default, so a release still running without these fields can go on adding events.
    promo_youtube_url = models.URLField(blank=True, default="", db_default="")
    promo_video_url = models.URLField(max_length=500, blank=True, default="", db_default="")
    default_room = models.ForeignKey(
        Room, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    default_layout = models.ForeignKey(
        Layout, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # When sales open for this event's dates (blank = as soon as a date is published).
    sales_open_at = models.DateTimeField(null=True, blank=True)
    # A published event is never erased: it is marked removed so orders and reports stay traceable.
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Showings cancelled by the removal whose refunds the background job has still to make.
    refunds_pending = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        """Show the event as its name.

        Returns:
            The event's name.
        """
        return self.name


class PriceTier(BaseModel):
    """A named price. With no event it is a template that new events start from."""

    event = models.ForeignKey(
        Event, null=True, blank=True, on_delete=models.CASCADE, related_name="tiers"
    )
    name = models.CharField(max_length=100)
    # Whole minor units (for example cents). Shown with the tenant's currency.
    amount_minor = models.PositiveIntegerField()
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["event", "name"], name="tier_name_unique_in_event"),
            models.UniqueConstraint(
                fields=["name"], condition=Q(event__isnull=True), name="template_tier_name_unique"
            ),
        ]

    def __str__(self) -> str:
        """Show the tier as its name.

        Returns:
            The tier's name.
        """
        return self.name


class SectionTier(BaseModel):
    """A price option a section of a layout offers for an event (for example Adult or Child).

    A section can have several. The one with the lowest ``sort_order`` is the default: it is what
    a seat is priced at until the buyer picks another.
    """

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="section_tiers")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="+")
    tier = models.ForeignKey(PriceTier, on_delete=models.CASCADE, related_name="section_tiers")
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "section", "tier"], name="one_row_per_section_tier"
            )
        ]


class Occurrence(BaseModel):
    """One showing of an event at a date and time, with its own seats.

    Its ID never changes, so a changed time keeps orders and tickets attached.
    """

    DRAFT = "draft"
    PUBLISHED = "published"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    # Moved to a new date, or to a date still to be announced. Sales and scanning are stopped, and
    # the room is free for others: the exclusion constraint below only covers published/paused.
    POSTPONED = "postponed"
    STATUSES = [
        (DRAFT, "Draft"),
        (PUBLISHED, "Published"),
        (PAUSED, "Paused"),
        (CANCELLED, "Cancelled"),
        (POSTPONED, "Postponed"),
    ]

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="occurrences")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="occurrences")
    layout = models.ForeignKey(Layout, on_delete=models.PROTECT, related_name="occurrences")
    # The layout's package version when published. Never changes afterwards.
    package_version = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, db_index=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    # End plus the room's gap, set at publish. Used only by the overlap rule.
    busy_until = models.DateTimeField(null=True, blank=True)
    public_sales_open_at = models.DateTimeField()
    staff_sales_open_at = models.DateTimeField(null=True, blank=True)
    sales_close_at = models.DateTimeField()
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["starts_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")), name="ends_after_start"
            ),
            # A room cannot be used twice at once, whichever event or layout is used.
            ExclusionConstraint(
                name="room_not_used_twice",
                expressions=[
                    (
                        TsTzRange("starts_at", "busy_until", RangeBoundary()),
                        RangeOperators.OVERLAPS,
                    ),
                    ("room", RangeOperators.EQUAL),
                ],
                condition=Q(status__in=["published", "paused"]),
            ),
        ]

    def __str__(self) -> str:
        """Show the showing as event name and start time.

        Returns:
            The event name with the start date and time.
        """
        return f"{self.event.name} at {self.starts_at:%Y-%m-%d %H:%M}"


class OccurrencePrice(BaseModel):
    """A price for one tier on one occurrence, such as a cheaper morning showing."""

    occurrence = models.ForeignKey(
        Occurrence, on_delete=models.CASCADE, related_name="price_overrides"
    )
    tier = models.ForeignKey(PriceTier, on_delete=models.CASCADE, related_name="+")
    amount_minor = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["occurrence", "tier"], name="one_override_per_tier")
        ]


class OccurrenceSeat(BaseModel):
    """A seat's state for one occurrence. Created at publish, never before.

    Selling A5 for 10:00 never touches A5 for 13:30: each has its own row.
    """

    AVAILABLE = "available"
    HELD = "held"
    SOLD = "sold"
    BLOCKED = "blocked"
    RESERVED = "reserved"
    STATUSES = [
        (AVAILABLE, "Available"),
        (HELD, "Held"),
        (SOLD, "Sold"),
        (BLOCKED, "Blocked"),
        (RESERVED, "Reserved"),
    ]

    occurrence = models.ForeignKey(Occurrence, on_delete=models.CASCADE, related_name="seats")
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="+")
    tier = models.ForeignKey(PriceTier, on_delete=models.PROTECT, related_name="+")
    price_minor = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUSES, default=AVAILABLE, db_index=True)
    # Plain IDs rather than foreign keys: holds and orders live in the booking app, which
    # depends on this one. The services keep them consistent; the constraints below check it.
    hold_id = models.UUIDField(null=True, blank=True, db_index=True)
    held_until = models.DateTimeField(null=True, blank=True)
    order_item_id = models.UUIDField(null=True, blank=True)
    # Which staff reservation keeps this seat (status "reserved"). A plain ID, like the others.
    reservation_id = models.UUIDField(null=True, blank=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["occurrence", "seat"], name="one_row_per_seat_occurrence"
            ),
            models.CheckConstraint(
                condition=~Q(status="held")
                | (Q(hold_id__isnull=False) & Q(held_until__isnull=False)),
                name="held_needs_hold_and_expiry",
            ),
            models.CheckConstraint(
                condition=~Q(status="sold") | Q(order_item_id__isnull=False),
                name="sold_needs_order_item",
            ),
        ]


class Postponement(BaseModel):
    """One announced postponement of an occurrence. Each plan is kept, so history is never lost.

    The occurrence keeps its ID, so orders, seats and QR codes carry over unless the tenant
    chose "start over".
    """

    KEEP = "keep"  # everyone keeps their seat for the new date
    KEEP_REFUND = "keep_refund"  # keep, and buyers may ask for their money back until a date
    START_OVER = "start_over"  # refund everyone and sell the showing afresh
    OPTIONS = [
        (KEEP, "Keep tickets and seats"),
        (KEEP_REFUND, "Keep tickets, offer refunds"),
        (START_OVER, "Start over"),
    ]

    occurrence = models.ForeignKey(
        Occurrence, on_delete=models.PROTECT, related_name="postponements"
    )
    option = models.CharField(max_length=12, choices=OPTIONS)
    old_starts_at = models.DateTimeField()
    old_ends_at = models.DateTimeField()
    # Both empty while the date is still to be announced.
    new_starts_at = models.DateTimeField(null=True, blank=True)
    new_ends_at = models.DateTimeField(null=True, blank=True)
    # Only for "keep, offer refunds": the last moment a buyer may ask, and how much comes back.
    refund_until = models.DateTimeField(null=True, blank=True)
    refund_percent = models.PositiveIntegerField(default=100)
    message = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(refund_percent__lte=100), name="refund_percent_at_most_100"
            )
        ]


class Reservation(BaseModel):
    """Seats kept for a named person (a VIP, sponsor, press or a group) until an end date.

    It can be made before an occurrence is published: the seats are then saved here and created as
    reserved at publish. It ends as paid tickets, free tickets, or released, and it never outlasts
    the occurrence's sales closing time.
    """

    ACTIVE = "active"
    CONVERTED = "converted"
    RELEASED = "released"
    EXPIRED = "expired"
    STATUSES = [
        (ACTIVE, "Active"),
        (CONVERTED, "Converted to tickets"),
        (RELEASED, "Released"),
        (EXPIRED, "Ran out"),
    ]

    occurrence = models.ForeignKey(
        Occurrence, on_delete=models.PROTECT, related_name="reservations"
    )
    holder_name = models.CharField(max_length=200)
    note = models.CharField(max_length=300, blank=True)
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE, db_index=True)
    # Set once the 24-hour warning email went out, so it is sent only once.
    warned_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        """Show the reservation as its holder.

        Returns:
            The holder's name and the showing.
        """
        return f"{self.holder_name} ({self.occurrence})"


class ReservationSeat(BaseModel):
    """One seat of a reservation. Active until it is converted, released or runs out."""

    CONVERTED = "converted"
    RELEASED = "released"
    EXPIRED = "expired"
    OUTCOMES = [(CONVERTED, "Converted"), (RELEASED, "Released"), (EXPIRED, "Ran out")]

    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="seats")
    occurrence = models.ForeignKey(Occurrence, on_delete=models.PROTECT, related_name="+")
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="+")
    seat_key = models.CharField(max_length=64)
    ended_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=10, choices=OUTCOMES, blank=True)

    class Meta:
        constraints = [
            # Two staff can never reserve one seat: the database refuses the second.
            models.UniqueConstraint(
                fields=["occurrence", "seat"],
                condition=Q(ended_at__isnull=True),
                name="one_active_reservation_per_seat",
            )
        ]
