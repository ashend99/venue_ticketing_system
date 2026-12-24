"""Removing a published event, and what happens to the tickets already sold.

A published event is not erased: its orders, payments and reports must stay. It is marked removed,
which takes it off the website and the staff lists. The person removing it chooses, for upcoming
showings, one of:

* ``refund`` - cancel the showings and refund every ticket in full.
* ``cancel`` - cancel the showings; refunds are started later, by hand.
* ``keep`` - the showings still happen and the tickets stay valid; only selling stops.
"""

from typing import cast
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import Event, Occurrence, OccurrenceSeat
from venue_ticketing.catalog.services import delete_drafts

from . import showings
from .services import BookingError

REFUND, CANCEL, KEEP = "refund", "cancel", "keep"
CHOICES = (REFUND, CANCEL, KEEP)

_LIVE = (Occurrence.PUBLISHED, Occurrence.PAUSED, Occurrence.POSTPONED)


def _event(event_id: UUID, lock: bool = False) -> Event:
    """Load an event that has not been removed.

    Args:
        event_id: Primary key of the event.
        lock: True to lock the row until the transaction ends.

    Returns:
        The event.
    """
    rows = Event.objects.select_for_update() if lock else Event.objects.all()
    event = rows.filter(pk=event_id, removed_at__isnull=True).first()
    if event is None:
        raise BookingError("not_found", "We could not find that event.", status=404)
    return event


def _upcoming(event: Event) -> list[Occurrence]:
    """Showings still to come: on sale, paused, or waiting for a new date.

    Args:
        event: The event concerned.

    Returns:
        The showings, oldest first.
    """
    now = timezone.now()
    return [
        o
        for o in event.occurrences.filter(status__in=_LIVE).order_by("starts_at")
        if o.status == Occurrence.POSTPONED or o.ends_at > now
    ]


def summary(event_id: UUID) -> dict[str, int | bool]:
    """What removing the event would affect.

    Args:
        event_id: Primary key of the event.

    Returns:
        Whether the event was ever published, and the upcoming showings and sold tickets.
    """
    event = _event(event_id)
    upcoming = _upcoming(event)
    return {
        "published": event.occurrences.exclude(status=Occurrence.DRAFT).exists(),
        "showings": len(upcoming),
        "tickets": OccurrenceSeat.objects.filter(
            occurrence__in=upcoming, status=OccurrenceSeat.SOLD
        ).count(),
    }


@transaction.atomic
def remove_event(event_id: UUID, actor: User, tickets: str) -> list[UUID]:
    """Remove a published event. The caller has checked the actor may do this.

    Args:
        event_id: Primary key of the event.
        actor: The staff user doing this (recorded in the audit log).
        tickets: One of ``CHOICES``: what happens to tickets for upcoming showings.

    Returns:
        IDs of the showings that were cancelled and need the background job.
    """
    if tickets not in CHOICES:
        raise BookingError("tickets_choice", "Choose what happens to the tickets.")
    event = _event(event_id, lock=True)
    if not event.occurrences.exclude(status=Occurrence.DRAFT).exists():
        raise BookingError(
            "not_published", "This event was never published. Delete it instead.", status=409
        )
    delete_drafts(event, actor)
    cancelled: list[UUID] = []
    for occurrence in _upcoming(event):
        if tickets == KEEP:
            locked = showings._locked(occurrence.pk)
            if locked.status == Occurrence.PUBLISHED:
                locked.status = Occurrence.PAUSED
                locked.save(update_fields=["status", "updated_at"])
            showings._stop_sales(locked)
        else:
            showings.cancel_occurrence(occurrence.pk, actor, "The event was removed.")
            cancelled.append(occurrence.pk)
    event.removed_at = timezone.now()
    event.removed_by = actor
    event.refunds_pending = [str(i) for i in cancelled] if tickets == REFUND else []
    event.save(update_fields=["removed_at", "removed_by", "refunds_pending", "updated_at"])
    record(actor, "event.removed", f"Removed event {event.name}", event, {"tickets": tickets})
    return cancelled


def finish_removal(event_id: UUID) -> int:
    """Cancel the orders of a removed event's showings and make the refunds that were asked for.

    Safe to run again: nothing is cancelled or refunded twice.

    Args:
        event_id: Primary key of the removed event.

    Returns:
        Number of refunds made.
    """
    event = Event.objects.select_related("removed_by").get(pk=event_id)
    made = 0
    waiting: list[str] = []
    for occurrence_id in event.refunds_pending:
        if showings.run_cancellation(UUID(occurrence_id)):  # pragma: no cover - interrupted
            waiting.append(occurrence_id)
            continue
        made += showings.refund_showing(UUID(occurrence_id), cast(User, event.removed_by))
    Event.objects.filter(pk=event.pk).update(refunds_pending=waiting)
    return made
