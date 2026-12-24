"""Rules for events, prices and occurrences."""

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError, Q
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.services import emit
from venue_ticketing.venues.models import Layout, Seat

from .models import (
    Event,
    Occurrence,
    OccurrencePrice,
    OccurrenceSeat,
    PriceTier,
    ReservationSeat,
    SectionTier,
)


class CatalogError(Exception):
    """A change to events or occurrences that the rules do not allow."""


@dataclass(frozen=True)
class Problem:
    """One reason an occurrence cannot be published."""

    code: str
    message: str


# Other parts of the system (payments, later) add their own publish checks here.
PublishCheck = Callable[[Occurrence], list[Problem]]
_publish_checks: list[PublishCheck] = []


def register_publish_check(check: PublishCheck) -> None:
    """Add a check that must pass before an occurrence can be published.

    Args:
        check: A function that takes an occurrence and returns a list of problems that stop
            publishing.
    """
    _publish_checks.append(check)


def db_now() -> datetime:
    """The database clock, so a web server with a wrong clock cannot open or close sales.

    Returns:
        The current time from the database.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        row = cursor.fetchone()
    if row is None:  # pragma: no cover - SELECT always returns a row
        raise RuntimeError("The database gave no time.")
    return row[0]


# ---- events, tiers ----------------------------------------------------------------------------


@transaction.atomic
def create_event(
    user: User | None,
    name: str,
    *,
    layout: Layout | None = None,
    use_templates: bool = True,
    **fields: Any,
) -> Event:
    """Create an event. Price tiers are copied from the templates unless told otherwise.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        name: The event's name; must not be blank.
        layout: The seat layout to use, or None for the event's default.
        use_templates: Copy the price templates into the new event as its tiers.
        fields: Other event fields to set, such as description or image_url.

    Returns:
        The new event.
    """
    if not name.strip():
        raise CatalogError("An event needs a name.")
    event = Event.objects.create(
        name=name.strip(),
        default_layout=layout,
        default_room=layout.room if layout else None,
        **fields,
    )
    if use_templates:
        PriceTier.objects.bulk_create(
            [
                PriceTier(
                    event=event, name=t.name, amount_minor=t.amount_minor, sort_order=t.sort_order
                )
                for t in PriceTier.objects.filter(event__isnull=True)
            ]
        )
    record(user, "event.created", f"Created event {event.name}", event)
    return event


@transaction.atomic
def add_tier(
    user: User | None, event: Event | None, name: str, amount_minor: int, sort_order: int = 0
) -> PriceTier:
    """Add a price tier to an event, or a template when ``event`` is None.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        event: The event to add the tier to, or None to make a price template.
        name: Tier name, for example "Front".
        amount_minor: Price in minor units (cents, pence and so on).
        sort_order: Position in lists; lower comes first.

    Returns:
        The new tier (a template when the event is None).
    """
    if not name.strip():
        raise CatalogError("A price tier needs a name.")
    if amount_minor < 0:
        raise CatalogError("A price cannot be negative.")
    if PriceTier.objects.filter(event=event, name=name.strip()).exists():
        raise CatalogError("That price name is already used.")
    tier = PriceTier.objects.create(
        event=event, name=name.strip(), amount_minor=amount_minor, sort_order=sort_order
    )
    record(user, "tier.created", f"Added price {tier.name}", event or tier)
    return tier


@transaction.atomic
def assign_sections(
    user: User | None,
    event: Event,
    layout: Layout,
    assignments: dict[str, PriceTier | Sequence[PriceTier]],
) -> None:
    """Choose the price options each section of a layout offers. Keys are section keys.

    A section may offer several options (for example Adult and Child). The first one listed is the
    default. The list given replaces what the section offered before.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        event: The event concerned.
        layout: The seat layout concerned.
        assignments: Map of section key to one tier, or to a list of tiers; every tier must belong
            to the event.
    """
    sections = {s.key: s for s in layout.sections.all()}
    chosen: dict[str, list[PriceTier]] = {}
    for key, value in assignments.items():
        tiers = [value] if isinstance(value, PriceTier) else list(value)
        if key not in sections:
            raise CatalogError(f"Unknown section {key}.")
        if not tiers:
            raise CatalogError("A section needs at least one price.")
        if any(tier.event_id != event.pk for tier in tiers):
            raise CatalogError("A section can only use the event's own prices.")
        chosen[key] = tiers
    with transaction.atomic():
        for key, tiers in chosen.items():
            section = sections[key]
            SectionTier.objects.filter(event=event, section=section).exclude(
                tier__in=tiers
            ).delete()
            for order, tier in enumerate(tiers):
                SectionTier.objects.update_or_create(
                    event=event, section=section, tier=tier, defaults={"sort_order": order}
                )
        record(user, "event.prices_assigned", f"Assigned prices on {event.name}", event)


def price_options(occurrence: Occurrence) -> dict[Any, list[dict[str, Any]]]:
    """The price options each section offers for a showing, default first.

    A showing's own price changes (for example a cheaper morning) are included.

    Args:
        occurrence: The showing (occurrence) concerned.

    Returns:
        A map of section ID to a list of options, each with tier_id, name and price_minor.
    """
    overrides = {o.tier_id: o.amount_minor for o in occurrence.price_overrides.all()}
    result: dict[Any, list[dict[str, Any]]] = {}
    rows = SectionTier.objects.filter(event=occurrence.event).select_related("tier")
    for row in rows.order_by("sort_order", "created_at"):
        result.setdefault(row.section_id, []).append(
            {
                "tier_id": row.tier_id,
                "name": row.tier.name,
                "price_minor": overrides.get(row.tier_id, row.tier.amount_minor),
            }
        )
    return result


def _default_sales_times(event: Event, starts_at: datetime) -> tuple[datetime, datetime]:
    """Sales times for a new showing, from the event's sales opening.

    Args:
        event: The event, whose sales opening is used.
        starts_at: Start time of the showing.

    Returns:
        The public open time and the close time (closing defaults to the start time).
    """
    return event.sales_open_at or min(timezone.now(), starts_at), starts_at


def shift_sales_times(occurrence: Occurrence, shift: timedelta) -> None:
    """Move a showing's sales times after its date moved. The caller saves.

    Closing stays the same distance from the start. A sales opening chosen for the event stays
    where it is; without one, opening moves with the date.

    Args:
        occurrence: The showing, already carrying its new start time.
        shift: How far the start moved.
    """
    occurrence.sales_close_at += shift
    opens = occurrence.event.sales_open_at
    if opens is None:
        occurrence.public_sales_open_at += shift
        if occurrence.staff_sales_open_at:
            occurrence.staff_sales_open_at += shift
        return
    occurrence.public_sales_open_at = opens
    if occurrence.staff_sales_open_at:
        occurrence.staff_sales_open_at = min(occurrence.staff_sales_open_at, opens)
    check_sales_times(
        occurrence.starts_at, opens, occurrence.sales_close_at, occurrence.staff_sales_open_at
    )


@transaction.atomic
def set_sales_opening(user: User | None, event: Event, opens: datetime) -> None:
    """Choose when sales open for an event and apply it to its upcoming dates.

    Draft, published and paused dates that have not started change, including ones already on
    sale. Sold tickets are not affected.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        event: The event concerned.
        opens: When the public can start buying.

    Raises:
        CatalogError: When an upcoming date starts before, or stops selling before, that time.
    """
    upcoming = event.occurrences.select_for_update().filter(
        status__in=[Occurrence.DRAFT, Occurrence.PUBLISHED, Occurrence.PAUSED],
        starts_at__gt=timezone.now(),
    )
    for occurrence in upcoming:
        staff = occurrence.staff_sales_open_at
        # Staff may still sell early, but never later than the public.
        occurrence.staff_sales_open_at = min(staff, opens) if staff else None
        occurrence.public_sales_open_at = opens
        check_sales_times(
            occurrence.starts_at,
            opens,
            occurrence.sales_close_at,
            occurrence.staff_sales_open_at,
        )
        occurrence.save(update_fields=["public_sales_open_at", "staff_sales_open_at", "updated_at"])
    event.sales_open_at = opens
    event.save(update_fields=["sales_open_at", "updated_at"])
    record(user, "event.sales_opening_set", f"Set when sales open for {event.name}", event)


def check_sales_times(
    starts_at: datetime,
    public_open: datetime,
    close: datetime,
    staff_open: datetime | None,
) -> None:
    """Sales times must run: staff open (optional) <= public open < close <= start.

    Args:
        starts_at: When the showing starts.
        public_open: When the public can start buying.
        close: When sales stop.
        staff_open: When staff may start selling, or None.
    """
    if public_open >= starts_at:
        raise CatalogError("Sales must open before the date starts.")
    if not public_open < close:
        raise CatalogError("Sales must open before they close.")
    if close > starts_at:
        raise CatalogError("Sales cannot close after the start.")
    if staff_open is not None and staff_open > public_open:
        raise CatalogError("Staff sales cannot open after public sales.")


@transaction.atomic
def create_occurrence(
    user: User | None,
    event: Event,
    starts_at: datetime,
    ends_at: datetime,
    *,
    layout: Layout | None = None,
    public_sales_open_at: datetime | None = None,
    sales_close_at: datetime | None = None,
    staff_sales_open_at: datetime | None = None,
) -> Occurrence:
    """Add a date and time to an event, as a draft.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        event: The event concerned.
        starts_at: When the showing starts.
        ends_at: When the showing ends.
        layout: The seat layout to use, or None for the event's default.
        public_sales_open_at: When the public can start buying, or None for the default.
        sales_close_at: When sales stop, or None for the default.
        staff_sales_open_at: When staff may start selling, or None.

    Returns:
        The new draft showing.
    """
    if event.removed_at is not None:
        raise CatalogError("This event was removed.")
    layout = layout or event.default_layout
    if layout is None:
        raise CatalogError("Choose a layout for this date and time.")
    if ends_at <= starts_at:
        raise CatalogError("A showing must end after it starts.")
    if public_sales_open_at is None and event.sales_open_at is None and starts_at <= timezone.now():
        # Sales would open "now", which is not before the start, so say what is really wrong.
        raise CatalogError("The start must be in the future.")
    default_open, default_close = _default_sales_times(event, starts_at)
    opens = public_sales_open_at or default_open
    close = sales_close_at or default_close
    check_sales_times(starts_at, opens, close, staff_sales_open_at)
    occurrence = Occurrence.objects.create(
        event=event,
        room=layout.room,
        layout=layout,
        starts_at=starts_at,
        ends_at=ends_at,
        public_sales_open_at=opens,
        sales_close_at=close,
        staff_sales_open_at=staff_sales_open_at,
    )
    record(user, "occurrence.created", f"Added {occurrence}", occurrence)
    return occurrence


def busy_window(occurrence: Occurrence) -> tuple[datetime, datetime]:
    """The span a room is taken: the start to the end plus the room's gap.

    Args:
        occurrence: The showing (occurrence) concerned.

    Returns:
        The start and end of the time the room is taken.
    """
    gap = timedelta(minutes=occurrence.room.gap_minutes)
    return occurrence.starts_at, occurrence.ends_at + gap


def overlap_warnings(occurrence: Occurrence) -> list[Occurrence]:
    """Published occurrences in the same room that clash with this one (used for draft warnings).

    Args:
        occurrence: The showing (occurrence) concerned.

    Returns:
        The clashing published showings.
    """
    start, end = busy_window(occurrence)
    return list(
        Occurrence.objects.filter(
            room=occurrence.room,
            status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED],
            starts_at__lt=end,
            busy_until__gt=start,
        )
        .exclude(pk=occurrence.pk)
        .select_related("event")
    )


def publish_problems(occurrence: Occurrence, now: datetime | None = None) -> list[Problem]:
    """Everything that stops this occurrence being published right now.

    Args:
        occurrence: The showing (occurrence) concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The problems found; empty when it can be published.
    """
    now = now or db_now()
    problems: list[Problem] = []
    if occurrence.status == Occurrence.CANCELLED:
        return [Problem("cancelled", "This date has been cancelled.")]
    if occurrence.status == Occurrence.POSTPONED:
        return [Problem("postponed", "This date was postponed. Set its new date to resume.")]
    if occurrence.starts_at <= now:
        problems.append(Problem("past", "The start must be in the future."))
    layout = occurrence.layout
    if layout.accepted_at is None:
        problems.append(Problem("layout_not_accepted", "The layout has not been confirmed yet."))
    in_service = layout.seats.filter(service_status=Seat.IN_SERVICE, excluded=False)
    if not in_service.exists():
        problems.append(Problem("no_seats", "The layout has no seats in service."))
    else:
        priced = SectionTier.objects.filter(event=occurrence.event).values("section_id")
        # order_by() clears the default seat ordering, which would stop distinct() from merging.
        unpriced = (
            in_service.exclude(section_id__in=priced).order_by().values("section__name").distinct()
        )
        names = sorted(row["section__name"] for row in unpriced)
        if names:
            problems.append(
                Problem(
                    "unpriced_sections",
                    f"No price is set for: {', '.join(names)}. Choose one under Price by section.",
                )
            )
    try:
        check_sales_times(
            occurrence.starts_at,
            occurrence.public_sales_open_at,
            occurrence.sales_close_at,
            occurrence.staff_sales_open_at,
        )
    except CatalogError as error:
        problems.append(Problem("sales_times", str(error)))
    for check in _publish_checks:
        problems.extend(check(occurrence))
    return problems


@transaction.atomic
def publish_occurrence(
    occurrence: Occurrence, user: User | None = None, now: datetime | None = None
) -> Occurrence:
    """Publish an occurrence: check it, create its seat records and mark it published.

    One transaction. Pressing the button twice publishes once, and a failed publish leaves no seat
    records behind.

    Args:
        occurrence: The showing (occurrence) concerned.
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The published showing.
    """
    occurrence = (
        Occurrence.objects.select_for_update()
        .select_related("room", "layout", "event")
        .get(pk=occurrence.pk)
    )
    if occurrence.status in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        return occurrence
    problems = publish_problems(occurrence, now)
    if problems:
        raise CatalogError(" ".join(p.message for p in problems))

    occurrence.status = Occurrence.PUBLISHED
    occurrence.published_at = now or timezone.now()
    occurrence.package_version = occurrence.layout.package_version
    occurrence.busy_until = busy_window(occurrence)[1]
    try:
        with transaction.atomic():
            occurrence.save()
    except IntegrityError as error:
        raise CatalogError("The room is already in use at that time.") from error

    tiers: dict[Any, PriceTier] = {}
    for st in SectionTier.objects.filter(event=occurrence.event).select_related("tier"):
        # The first option of each section (lowest sort_order) is its default price.
        tiers.setdefault(st.section_id, st.tier)
    overrides = {o.tier_id: o.amount_minor for o in occurrence.price_overrides.all()}
    # Seats reserved while this was a draft are created already reserved, in this transaction.
    kept = {
        row.seat_id: row.reservation_id
        for row in ReservationSeat.objects.filter(occurrence=occurrence, ended_at__isnull=True)
    }
    OccurrenceSeat.objects.bulk_create(
        [
            OccurrenceSeat(
                occurrence=occurrence,
                seat=seat,
                tier=tiers[seat.section_id],
                price_minor=overrides.get(
                    tiers[seat.section_id].pk, tiers[seat.section_id].amount_minor
                ),
                status=OccurrenceSeat.RESERVED if seat.pk in kept else OccurrenceSeat.AVAILABLE,
                reservation_id=kept.get(seat.pk),
            )
            for seat in occurrence.layout.seats.filter(excluded=False)
        ]
    )
    record(user, "occurrence.published", f"Published {occurrence}", occurrence)
    emit("occurrence.published", {"occurrence_id": str(occurrence.pk)})
    return occurrence


def _taken(occurrence: Occurrence) -> bool:
    """Say whether any seat of the showing is in use.

    Args:
        occurrence: The showing (occurrence) concerned.

    Returns:
        True when any seat is held, reserved, blocked or sold.
    """
    return occurrence.seats.exclude(status=OccurrenceSeat.AVAILABLE).exists()


@transaction.atomic
def unpublish_occurrence(occurrence: Occurrence, user: User | None = None) -> Occurrence:
    """Back to draft, only while nothing is held, reserved, blocked or sold.

    Args:
        occurrence: The showing (occurrence) concerned.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Returns:
        The showing, back as a draft.
    """
    occurrence = Occurrence.objects.select_for_update().get(pk=occurrence.pk)
    if occurrence.status == Occurrence.DRAFT:
        return occurrence
    if occurrence.status == Occurrence.CANCELLED:
        raise CatalogError("A cancelled date cannot go back to draft.")
    if _taken(occurrence):
        raise CatalogError(
            "Seats are already held, sold or set aside, so this cannot go back to draft."
        )
    occurrence.seats.all().delete()
    occurrence.status = Occurrence.DRAFT
    occurrence.published_at = None
    occurrence.busy_until = None
    occurrence.package_version = None
    occurrence.save()
    record(user, "occurrence.unpublished", f"Back to draft: {occurrence}", occurrence)
    return occurrence


@transaction.atomic
def set_paused(occurrence: Occurrence, paused: bool, user: User | None = None) -> Occurrence:
    """Pause or resume sales. Holds and payments already started can finish.

    Args:
        occurrence: The showing (occurrence) concerned.
        paused: True to pause sales, False to resume.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Returns:
        The showing after the change.
    """
    occurrence = Occurrence.objects.select_for_update().get(pk=occurrence.pk)
    wanted = Occurrence.PAUSED if paused else Occurrence.PUBLISHED
    if occurrence.status not in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        raise CatalogError("Only a published date can be paused or resumed.")
    if not paused and occurrence.event.removed_at is not None:
        raise CatalogError("This event was removed, so its sales cannot resume.")
    if occurrence.status != wanted:
        occurrence.status = wanted
        occurrence.save(update_fields=["status", "updated_at"])
        record(
            user,
            "occurrence.paused" if paused else "occurrence.resumed",
            str(occurrence),
            occurrence,
        )
    return occurrence


@transaction.atomic
def reschedule_occurrence(
    occurrence: Occurrence, starts_at: datetime, ends_at: datetime, user: User | None = None
) -> Occurrence:
    """Change the time. The occurrence keeps its ID, so orders and tickets stay attached.

    After a sale the change must go through the postponement flow instead.

    Args:
        occurrence: The showing (occurrence) concerned.
        starts_at: When the showing starts.
        ends_at: When the showing ends.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Returns:
        The showing at its new time.
    """
    occurrence = Occurrence.objects.select_for_update().select_related("room").get(pk=occurrence.pk)
    if ends_at <= starts_at:
        raise CatalogError("A showing must end after it starts.")
    if occurrence.status != Occurrence.DRAFT and _taken(occurrence):
        raise CatalogError(
            "Seats are already sold or held, so the time must be changed by postponing."
        )
    shift = starts_at - occurrence.starts_at
    occurrence.starts_at, occurrence.ends_at = starts_at, ends_at
    shift_sales_times(occurrence, shift)
    if occurrence.status in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        occurrence.busy_until = busy_window(occurrence)[1]
    try:
        with transaction.atomic():
            occurrence.save()
    except IntegrityError as error:
        raise CatalogError("The room is already in use at that time.") from error
    record(user, "occurrence.rescheduled", f"Moved {occurrence}", occurrence)
    return occurrence


@transaction.atomic
def set_price_override(
    user: User | None, occurrence: Occurrence, tier: PriceTier, amount_minor: int | None
) -> None:
    """Override (or clear) one tier's price for one occurrence. Only before publishing.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        occurrence: The showing (occurrence) concerned.
        tier: The price tier concerned.
        amount_minor: The override price in minor units, or None to clear it.
    """
    if occurrence.status != Occurrence.DRAFT:
        raise CatalogError("Prices on a published date change through the event's prices.")
    if tier.event_id != occurrence.event_id:
        raise CatalogError("That price belongs to a different event.")
    if amount_minor is None:
        OccurrencePrice.objects.filter(occurrence=occurrence, tier=tier).delete()
    else:
        OccurrencePrice.objects.update_or_create(
            occurrence=occurrence, tier=tier, defaults={"amount_minor": amount_minor}
        )
    record(user, "occurrence.price_override", f"Price override on {occurrence}", occurrence)


@transaction.atomic
def set_staff_sales_open(
    user: User | None, occurrence: Occurrence, open_at: datetime | None
) -> Occurrence:
    """Let staff sell before the public can: set (or clear) the earlier staff opening time.

    The caller checks the permission and spends the manager's approval. One approval opens it for
    this showing; later desk and phone sales are instant.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        occurrence: The showing (occurrence) concerned.
        open_at: When staff sales open, or None to open them with the public.

    Returns:
        The showing after the change.
    """
    occurrence = Occurrence.objects.select_for_update().get(pk=occurrence.pk)
    if occurrence.status not in (Occurrence.DRAFT, Occurrence.PUBLISHED, Occurrence.PAUSED):
        raise CatalogError("Staff sales cannot be changed on this date any more.")
    if open_at is not None:
        check_sales_times(
            occurrence.starts_at,
            occurrence.public_sales_open_at,
            occurrence.sales_close_at,
            open_at,
        )
    occurrence.staff_sales_open_at = open_at
    occurrence.save(update_fields=["staff_sales_open_at", "updated_at"])
    record(
        user,
        "occurrence.staff_sales_opened",
        f"Staff sales of {occurrence} open at "
        + (open_at.isoformat() if open_at else "the public time"),
        occurrence,
    )
    return occurrence


@transaction.atomic
def change_tier_price(user: User | None, tier: PriceTier, amount_minor: int) -> PriceTier:
    """Change a tier's price. New seats pick it up; seats already created keep their price.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        tier: The price tier concerned.
        amount_minor: Price in minor units (cents, pence and so on).

    Returns:
        The tier with its new price.
    """
    if amount_minor < 0:
        raise CatalogError("A price cannot be negative.")
    old = tier.amount_minor
    tier.amount_minor = amount_minor
    tier.save(update_fields=["amount_minor", "updated_at"])
    record(user, "tier.price_changed", f"{tier.name}: {old} to {amount_minor}", tier)
    return tier


def delete_tier(user: User | None, tier: PriceTier) -> None:
    """Delete a price: a template, or an event price that nothing is using.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        tier: The price tier concerned.
    """
    if tier.section_tiers.exists():
        raise CatalogError("A section uses this price. Remove it under Price by section first.")
    name = tier.name
    owner = tier.event
    try:
        with transaction.atomic():
            tier.delete()
    except ProtectedError as error:
        raise CatalogError("A published date uses this price, so it cannot be deleted.") from error
    record(user, "tier.deleted", f"Deleted price {name}", owner)


def delete_occurrence(occurrence: Occurrence, user: User | None = None) -> None:
    """Drafts can be deleted. Anything published must be unpublished or cancelled first.

    Args:
        occurrence: The showing (occurrence) concerned.
        user: The staff user making the change (recorded in the audit log); None for system
            work.
    """
    if occurrence.status != Occurrence.DRAFT:
        raise CatalogError("Only a draft can be deleted.")
    with transaction.atomic():
        record(user, "occurrence.deleted", f"Deleted {occurrence}", occurrence)
        occurrence.delete()


@transaction.atomic
def delete_drafts(event: Event, user: User | None = None) -> tuple[int, int]:
    """Delete every draft date of an event. Published and paused dates are not touched.

    A draft that was on sale before may still have old records pointing at it; it is kept.

    Args:
        event: The event concerned.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Returns:
        How many drafts were deleted, and how many had to be kept.
    """
    deleted = kept = 0
    for occurrence in event.occurrences.filter(status=Occurrence.DRAFT):
        try:
            delete_occurrence(occurrence, user)
            deleted += 1
        except ProtectedError:
            kept += 1
    return deleted, kept


@transaction.atomic
def delete_event(event: Event, user: User | None = None) -> None:
    """Delete an event with its prices and draft dates.

    Once any date has been published, paused, postponed or cancelled the event has a history
    (orders, tickets, reports), so it is kept; cancel its dates instead.

    Args:
        event: The event concerned.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Raises:
        CatalogError: When a date has gone beyond draft.
    """
    if event.occurrences.exclude(status=Occurrence.DRAFT).exists():
        raise CatalogError(
            "This event has dates that were published, so it cannot be deleted. "
            "Cancel its dates instead."
        )
    record(user, "event.deleted", f"Deleted event {event.name}", event)
    event.occurrences.all().delete()
    event.delete()


# ---- bulk scheduling --------------------------------------------------------------------------


def bulk_schedule(
    user: User | None,
    event: Event,
    days: Iterable[date],
    start_times: Iterable[time],
    duration_minutes: int,
    layout: Layout | None = None,
    zone_name: str | None = None,
) -> list[Occurrence]:
    """Create draft occurrences, one per day and start time, in the tenant's time zone.

    Args:
        user: The staff user making the change (recorded in the audit log); None for system
            work.
        event: The event concerned.
        days: The dates to schedule on.
        start_times: The start times on each day.
        duration_minutes: How long each showing lasts, in minutes.
        layout: The seat layout to use, or None for the event's default.
        zone_name: Time zone name for the dates; defaults to the tenant's.

    Returns:
        The draft showings created.
    """
    if duration_minutes <= 0:
        raise CatalogError("The duration must be longer than zero.")
    zone = ZoneInfo(zone_name or TenantSettings.load().time_zone)
    made = []
    with transaction.atomic():
        for day in days:
            for at in start_times:
                start = datetime.combine(day, at, tzinfo=zone)
                made.append(
                    create_occurrence(
                        user,
                        event,
                        start,
                        start + timedelta(minutes=duration_minutes),
                        layout=layout,
                    )
                )
    return made


def publish_many(occurrence_ids: Iterable[Any], user: User | None = None) -> dict[str, Any]:
    """Publish several occurrences, each in its own transaction, and report progress.

    Safe to run again after an interruption: already-published ones are skipped, so nothing is
    duplicated. Failures are reported per occurrence and do not stop the rest.

    Args:
        occurrence_ids: IDs of the showings to publish.
        user: The staff user making the change (recorded in the audit log); None for system
            work.

    Returns:
        A dict with the number published and a map of failures by showing ID.
    """
    published, failed = 0, {}
    for occurrence in Occurrence.objects.filter(pk__in=list(occurrence_ids)).order_by("starts_at"):
        try:
            publish_occurrence(occurrence, user)
            published += 1
        except CatalogError as error:
            failed[str(occurrence.pk)] = str(error)
    return {"published": published, "failed": failed}


# ---- sale status and availability -------------------------------------------------------------


def sale_status(occurrence: Occurrence, now: datetime | None = None, staff: bool = False) -> str:
    """Where sales stand, worked out from the clock. No job has to run on time to open sales.

    Opening is inclusive and closing is exclusive: at exactly the open time sales are open, and at
    exactly the close time they are closed.

    Args:
        occurrence: The showing (occurrence) concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.
        staff: True when judging for staff, who may sell before the public sales open time.

    Returns:
        One of draft, cancelled, postponed, paused, coming_soon, on_sale, sold_out or closed.
    """
    if occurrence.status == Occurrence.DRAFT:
        return "draft"
    if occurrence.status == Occurrence.CANCELLED:
        return "cancelled"
    if occurrence.status == Occurrence.POSTPONED:
        return "postponed"
    if occurrence.status == Occurrence.PAUSED:
        return "paused"
    now = now or db_now()
    opens = occurrence.public_sales_open_at
    if staff and occurrence.staff_sales_open_at:
        opens = min(opens, occurrence.staff_sales_open_at)
    if now >= occurrence.sales_close_at:
        return "closed"
    if now < opens:
        return "coming_soon"
    return "on_sale"


_STATUS_CHARS = {
    OccurrenceSeat.AVAILABLE: "A",
    OccurrenceSeat.HELD: "H",
    OccurrenceSeat.SOLD: "S",
    OccurrenceSeat.BLOCKED: "B",
    OccurrenceSeat.RESERVED: "R",
}


def availability_string(
    occurrence: Occurrence, now: datetime | None = None, staff: bool = False
) -> str:
    """One character per seat in the layout's seat order: A, H, S, B, R, or O (out of service).

    Buyers never see why a seat is unavailable, so a reserved seat shows as blocked (B) to them.
    Staff see R.

    Character n always means the same seat, because the order is the layout's own. A hold whose time
    has run out counts as free at once, whether or not the tidy-up job has run.

    Args:
        occurrence: The showing (occurrence) concerned.
        now: The current time; passed in by tests, otherwise read from the database clock.
        staff: True for the staff view, which can tell a reserved seat from a blocked one.

    Returns:
        A string with one letter per seat.
    """
    now = now or db_now()
    rows = (
        occurrence.seats.select_related("seat")
        .order_by("seat__sort_order", "seat__seat_key")
        .values_list("status", "seat__service_status", "held_until")
    )
    chars = []
    for status, service, held_until in rows:
        if status == OccurrenceSeat.HELD and held_until is not None and held_until <= now:
            status = OccurrenceSeat.AVAILABLE
        if status in (OccurrenceSeat.SOLD, OccurrenceSeat.HELD):
            chars.append(_STATUS_CHARS[status])  # a sold or held seat stays visible as such
        elif service == Seat.OUT_OF_SERVICE:
            chars.append("O")
        else:
            chars.append(_STATUS_CHARS[status])
    result = "".join(chars)
    return result if staff else result.replace("R", "B")


def availability_tag(availability: str) -> str:
    """A short hash of the availability string, so unchanged data can be answered cheaply.

    Args:
        availability: The availability string to hash.

    Returns:
        A short hash of the string.
    """
    return hashlib.sha256(availability.encode()).hexdigest()[:16]


def visible_events() -> Any:
    """Events buyers can see: those with at least one published (or paused) occurrence.

    Returns:
        A queryset of events buyers may see.
    """
    return Event.objects.filter(
        Q(occurrences__status=Occurrence.PUBLISHED) | Q(occurrences__status=Occurrence.PAUSED),
        removed_at__isnull=True,
    ).distinct()
