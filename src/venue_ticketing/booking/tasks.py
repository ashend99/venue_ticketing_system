"""Background jobs for booking. Each is safe to run twice."""

from uuid import UUID

from celery import shared_task

from venue_ticketing.catalog.models import Event, Postponement

from . import corrections, emails, removal, reservations, services, showings


@shared_task(name="booking.expire")
def expire() -> dict[str, int]:
    """Expire unpaid orders and lapsed holds. Availability never depends on this running.

    Returns:
        Counts of orders and holds expired.
    """
    return {
        "orders": services.expire_orders(),
        "holds": services.expire_holds(),
        "seat_changes": corrections.expire_seat_changes(),
    }


@shared_task(name="booking.send_missing_confirmations")
def send_missing_confirmations() -> int:
    """Send confirmation emails that were lost.

    Returns:
        Number of emails sent.
    """
    return emails.send_missing_confirmations()


@shared_task(name="booking.run_cancellation")
def run_cancellation(occurrence_id: str, plan_id: str | None = None) -> int:
    """Cancel every waiting order of a showing, in batches. Returns what is still waiting.

    Args:
        occurrence_id: Primary key of the showing, as text (Celery sends plain values).
        plan_id: Primary key of the start-over postponement as text, or None.

    Returns:
        Number of orders still waiting.
    """
    plan = Postponement.objects.get(pk=plan_id) if plan_id else None
    return showings.run_cancellation(UUID(occurrence_id), plan)


@shared_task(name="booking.finish_removal")
def finish_removal(event_id: str) -> int:
    """Cancel and refund the orders of a removed event.

    Args:
        event_id: Primary key of the event, as text.

    Returns:
        Number of refunds made.
    """
    return removal.finish_removal(UUID(event_id))


@shared_task(name="booking.send_postponement_notices")
def send_postponement_notices(plan_id: str, kind: str = "announced") -> int:
    """Email buyers about a postponement. Safe to run again: nobody is emailed twice.

    Args:
        plan_id: Primary key of the postponement, as text.
        kind: Which notice to send: "announced" or "date_set".

    Returns:
        Number of emails sent.
    """
    return showings.send_notices(UUID(plan_id), kind)


@shared_task(name="booking.resume_showing_jobs")
def resume_showing_jobs() -> dict[str, int]:
    """Pick up cancellations and email batches that stopped before the end.

    Returns:
        Counts of the jobs that were started again.
    """
    work = showings.unfinished_work()
    for occurrence_id in work["cancelled"]:
        showings.run_cancellation(occurrence_id)
    for plan in Postponement.objects.filter(pk__in=work["start_overs"]):
        showings.run_cancellation(plan.occurrence_id, plan)
    for plan_id in work["notices"]:
        for kind in ("announced", "date_set"):
            showings.send_notices(plan_id, kind)
    refunds = list(Event.objects.exclude(refunds_pending=[]).values_list("pk", flat=True))
    for event_id in refunds:
        removal.finish_removal(event_id)
    counts = {key: len(value) for key, value in work.items()}
    if refunds:
        counts["removals"] = len(refunds)
    return counts


@shared_task(name="booking.expire_reservations")
def expire_reservations() -> dict[str, int]:
    """Warn about reservations ending within a day, and release the ones that ended.

    Returns:
        Counts of reservations released and warned.
    """
    return reservations.expire_due()
