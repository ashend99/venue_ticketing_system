"""Cancelling and postponing a showing (an occurrence) or a whole event.

Both stop sales first and release open holds and unpaid orders. The orders themselves are then
handled in batches that can be stopped and started again: the database is the progress record,
so a batch never repeats work and nobody is cancelled, emailed or refunded twice.
"""

import logging
import smtplib
from datetime import datetime
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat, Postponement
from venue_ticketing.catalog.services import busy_window, db_now
from venue_ticketing.events.services import emit
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Refund

from . import cancellation, emails, reservations, services
from .models import Hold, Order, OrderItem, PostponementNotice
from .services import BookingError

logger = logging.getLogger(__name__)

# What counts as a failed email: the mail server or the network refused.
_SEND_ERRORS = (OSError, smtplib.SMTPException)


def _stop_sales(occurrence: Occurrence) -> None:
    """Release open holds, unpaid orders and reservations. The caller holds the occurrence's lock.

    Args:
        occurrence: The showing (occurrence) concerned.
    """
    reservations.release_for_occurrence(occurrence, db_now())
    for hold in Hold.objects.select_for_update().filter(occurrence=occurrence, status=Hold.ACTIVE):
        services._release_locked(hold)
    for order in Order.objects.select_for_update().filter(
        occurrence=occurrence, status=Order.PENDING
    ):
        order.status = Order.EXPIRED
        order.save(update_fields=["status", "updated_at"])
        OccurrenceSeat.objects.filter(hold_id=order.hold_id, status=OccurrenceSeat.HELD).update(
            status=OccurrenceSeat.AVAILABLE, hold_id=None, held_until=None
        )
        if order.hold_id is not None:  # pragma: no branch
            Hold.objects.filter(id=order.hold_id).update(status=Hold.EXPIRED)


def _locked(occurrence_id: UUID) -> Occurrence:
    """Load a showing with a row lock, or raise a 404 booking error.

    Args:
        occurrence_id: Primary key of the showing to lock.

    Returns:
        The locked showing.
    """
    occurrence = (
        Occurrence.objects.select_for_update().select_related("room").filter(pk=occurrence_id)
    ).first()
    if occurrence is None:
        raise BookingError("not_found", "We could not find that date.", status=404)
    return occurrence


# ---- cancelling a showing or an event ----------------------------------------------------------


@transaction.atomic
def cancel_occurrence(occurrence_id: UUID, actor: User, reason: str = "") -> Occurrence:
    """Cancel one showing: sales stop now. Its orders are cancelled by ``run_cancellation``.

    Pressing the button twice cancels once. Refunds are a separate staff action.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        actor: The staff user doing this (recorded in the audit log).
        reason: Free-text reason, kept in the audit log and sent to buyers.

    Returns:
        The cancelled showing.
    """
    occurrence = _locked(occurrence_id)
    if occurrence.status == Occurrence.CANCELLED:
        return occurrence
    if occurrence.status == Occurrence.DRAFT:
        raise BookingError(
            "not_published", "A draft has nothing to cancel. Delete it instead.", status=409
        )
    occurrence.status = Occurrence.CANCELLED
    occurrence.save(update_fields=["status", "updated_at"])
    _stop_sales(occurrence)
    record(actor, "occurrence.cancelled", f"Cancelled {occurrence}", occurrence, {"reason": reason})
    emit("occurrence.cancelled", {"occurrence_id": str(occurrence.pk)})
    return occurrence


@transaction.atomic
def cancel_event(event_id: UUID, actor: User, reason: str = "") -> list[UUID]:
    """Cancel every showing of an event that is on sale or postponed. Returns their IDs.

    Args:
        event_id: Primary key of the event.
        actor: The staff user doing this (recorded in the audit log).
        reason: Free-text reason, kept in the audit log and sent to buyers.

    Returns:
        IDs of the showings that were cancelled.
    """
    ids = list(
        Occurrence.objects.filter(
            event_id=event_id,
            status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED, Occurrence.POSTPONED],
        )
        .order_by("id")
        .values_list("pk", flat=True)
    )
    for occurrence_id in ids:
        cancel_occurrence(occurrence_id, actor, reason)
    return ids


def _to_cancel(occurrence_id: UUID, plan: Postponement | None) -> Any:
    """Paid orders of a showing that still have seats to cancel.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        plan: The start-over postponement whose orders are being handled, or None for a plain
            cancellation.

    Returns:
        A queryset of paid orders still having seats to cancel.
    """
    orders = Order.objects.filter(
        occurrence_id=occurrence_id, status=Order.PAID, items__cancelled_at__isnull=True
    )
    if plan is not None:
        # Only orders paid before the announcement: new buyers for the new date are safe.
        orders = orders.filter(paid_at__lte=plan.created_at)
    return orders.distinct()


def orders_remaining(occurrence_id: UUID, plan: Postponement | None = None) -> int:
    """How many orders a cancellation or start-over still has to deal with.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        plan: The start-over postponement whose orders are being handled, or None for a plain
            cancellation.

    Returns:
        Number of orders still to handle.
    """
    return int(_to_cancel(occurrence_id, plan).count())


def progress(occurrence_id: UUID, plan: Postponement | None = None) -> dict[str, int]:
    """Orders done and orders still to do, for the progress bar.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        plan: The start-over postponement whose orders are being handled, or None for a plain
            cancellation.

    Returns:
        A dict with "total" and "remaining" order counts.
    """
    remaining = orders_remaining(occurrence_id, plan)
    everything = Order.objects.filter(
        occurrence_id=occurrence_id, status__in=[Order.PAID, Order.CANCELLED]
    )
    if plan is not None:
        everything = everything.filter(paid_at__lte=plan.created_at)
    return {"total": everything.count(), "remaining": remaining}


def cancel_batch(
    occurrence_id: UUID,
    plan: Postponement | None = None,
    limit: int | None = None,
    now: datetime | None = None,
) -> int:
    """Cancel up to ``limit`` orders. Returns how many are still waiting.

    For a cancelled showing only the seats are cancelled. For a start-over postponement each order
    is also refunded in full, because the approver approved the whole plan.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        plan: The start-over postponement whose orders are being handled, or None for a plain
            cancellation.
        limit: Most orders to handle in this batch.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Number of orders still waiting after this batch.
    """
    limit = limit or settings.CANCEL_BATCH_SIZE
    ids = list(_to_cancel(occurrence_id, plan).order_by("pk").values_list("pk", flat=True)[:limit])
    for order_id in ids:
        saved: list[Refund] = []
        try:
            with transaction.atomic():
                cause = cancellation.CAUSE_START_OVER if plan else cancellation.CAUSE_SHOWING
                items = cancellation.cancel_items(order_id, [], None, cause, "Showing", now)
                if plan is not None:
                    saved = _refund_in_full(order_id, items, plan)
        except BookingError:  # pragma: no cover - someone cancelled it a moment ago
            continue
        refunds.process_all(saved)
        if plan is None:
            emails.notify_showing_cancelled(
                Order.objects.select_related("contact").get(pk=order_id)
            )
    return orders_remaining(occurrence_id, plan)


def _refund_in_full(order_id: UUID, items: list[OrderItem], plan: Postponement) -> list[Refund]:
    """Refund the remaining price of the given seats.

    Args:
        order_id: Primary key of the order to refund.
        items: Order items whose price is refunded.
        plan: The start-over postponement (gives the requesting staff user).

    Returns:
        The refunds created (empty when nothing is owed).
    """
    due = sum(item.price_minor - item.refunded_minor for item in items)
    amount = min(due, refunds.refundable_left(order_id))
    if amount <= 0:
        return []
    return refunds.create_refunds(
        order_id,
        amount,
        Refund.STAFF,
        plan.created_by,
        "Postponement: start over",
        [item.seat_key for item in items],
    )


def run_cancellation(occurrence_id: UUID, plan: Postponement | None = None) -> int:
    """Work through every waiting order in batches. Safe to start again after a crash.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        plan: The start-over postponement whose orders are being handled, or None for a plain
            cancellation.

    Returns:
        Number of orders still waiting when it stopped (0 when finished).
    """
    remaining = orders_remaining(occurrence_id, plan)
    while remaining:
        after = cancel_batch(occurrence_id, plan)
        if after >= remaining:  # pragma: no cover - nothing moved; stop instead of looping
            break
        remaining = after
    return remaining


def refund_showing(occurrence_id: UUID, actor: User, approval_id: UUID | None = None) -> int:
    """Refund every seat cancelled because the showing was cancelled. Returns refunds made.

    Separate from cancelling, and safe to repeat: each seat counts what it was refunded, so nobody
    is refunded twice and an interrupted run simply carries on.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        actor: The staff user doing this (recorded in the audit log).
        approval_id: ID of an approved request that lets a needs-approval role act; spent in the
            same transaction.

    Returns:
        Number of refunds created.
    """
    made = 0
    candidates = Order.objects.filter(
        occurrence_id=occurrence_id,
        items__cancel_cause__in=[cancellation.CAUSE_SHOWING, cancellation.CAUSE_START_OVER],
    ).distinct()
    for order_id in list(candidates.order_by("pk").values_list("pk", flat=True)):
        with transaction.atomic():
            items = list(
                OrderItem.objects.filter(
                    order_id=order_id,
                    cancel_cause__in=[cancellation.CAUSE_SHOWING, cancellation.CAUSE_START_OVER],
                )
            )
            due = sum(item.price_minor - item.refunded_minor for item in items)
            amount = min(due, refunds.refundable_left(order_id))
            saved = (
                refunds.create_refunds(
                    order_id,
                    amount,
                    Refund.STAFF,
                    actor,
                    "Showing cancelled",
                    [item.seat_key for item in items if item.refunded_minor < item.price_minor],
                    approval_id,
                )
                if amount > 0
                else []
            )
        refunds.process_all(saved)
        made += len(saved)
    return made


# ---- postponing --------------------------------------------------------------------------------


def _apply_date(occurrence: Occurrence, starts_at: datetime, ends_at: datetime) -> None:
    """Move the occurrence to its new date and put it back on sale. Refuses a room clash.

    Args:
        occurrence: The showing (occurrence) concerned.
        starts_at: Proposed new start time, or None while the date is still to be announced.
        ends_at: Proposed new end time, or None while the date is still to be announced.
    """
    shift = starts_at - occurrence.starts_at
    occurrence.starts_at, occurrence.ends_at = starts_at, ends_at
    # Sales times keep their distance from the start.
    occurrence.public_sales_open_at += shift
    occurrence.sales_close_at += shift
    if occurrence.staff_sales_open_at:
        occurrence.staff_sales_open_at += shift
    occurrence.status = Occurrence.PUBLISHED
    occurrence.busy_until = busy_window(occurrence)[1]
    try:
        with transaction.atomic():
            occurrence.save()
    except IntegrityError as error:
        raise BookingError(
            "room_busy", "The room is already in use at that time.", status=409
        ) from error


def _check_dates(starts_at: datetime | None, ends_at: datetime | None, now: datetime) -> None:
    """Check a proposed new date and raise a booking error if it makes no sense.

    Args:
        starts_at: Proposed new start time, or None while the date is still to be announced.
        ends_at: Proposed new end time, or None while the date is still to be announced.
        now: Current time; passed in by tests, otherwise read from the database clock.
    """
    if (starts_at is None) != (ends_at is None):
        raise BookingError("dates_invalid", "Give both the start and the end, or neither.")
    if starts_at is not None and ends_at is not None:
        if ends_at <= starts_at:
            raise BookingError("dates_invalid", "The showing must end after it starts.")
        if starts_at <= now:
            raise BookingError("dates_invalid", "The new date must be in the future.")


@transaction.atomic
def announce_postponement(
    occurrence_id: UUID,
    actor: User,
    option: str,
    new_starts_at: datetime | None = None,
    new_ends_at: datetime | None = None,
    refund_until: datetime | None = None,
    refund_percent: int = 100,
    message: str = "",
    now: datetime | None = None,
) -> Postponement:
    """Announce a postponement as one transaction.

    The occurrence is marked postponed, holds and unpaid orders are released, the plan is saved with
    an audit entry and an ``occurrence.postponed`` event, and every paid order gets a notice to be
    emailed after the commit. With a known date the showing moves at once and sales resume; with
    none it stays postponed until ``set_new_date``.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        actor: The staff user doing this (recorded in the audit log).
        option: What happens to tickets: keep, keep_refund or start_over.
        new_starts_at: New start time, or None while the date is still to be announced.
        new_ends_at: New end time, or None while the date is still to be announced.
        refund_until: Last moment buyers may ask for their money back (keep_refund only).
        refund_percent: Share of the price handed back to buyers who take the refund offer (1 to
            100).
        message: Optional note for buyers, shown on the page and in the email.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The saved postponement record.
    """
    now = now or db_now()
    occurrence = _locked(occurrence_id)
    if occurrence.status not in (Occurrence.PUBLISHED, Occurrence.PAUSED, Occurrence.POSTPONED):
        raise BookingError(
            "not_postponable", "Only a showing that is on sale can be postponed.", status=409
        )
    if option not in {value for value, _ in Postponement.OPTIONS}:
        raise BookingError("option_invalid", "Choose what happens to existing tickets.")
    _check_dates(new_starts_at, new_ends_at, now)
    if option == Postponement.KEEP_REFUND:
        if refund_until is None or refund_until <= now:
            raise BookingError("refund_window_required", "Choose when the refund offer ends.")
        if not 1 <= refund_percent <= 100:
            raise BookingError("refund_percent_invalid", "The refund must be 1 to 100 percent.")
    else:
        refund_until, refund_percent = None, 100

    plan = Postponement.objects.create(
        occurrence=occurrence,
        option=option,
        old_starts_at=occurrence.starts_at,
        old_ends_at=occurrence.ends_at,
        new_starts_at=new_starts_at,
        new_ends_at=new_ends_at,
        refund_until=refund_until,
        refund_percent=refund_percent,
        message=message.strip(),
        created_by=actor,
    )
    occurrence.status = Occurrence.POSTPONED
    occurrence.save(update_fields=["status", "updated_at"])
    _stop_sales(occurrence)
    PostponementNotice.objects.bulk_create(
        PostponementNotice(postponement=plan, order=order)
        for order in Order.objects.filter(occurrence=occurrence, status=Order.PAID)
    )
    if new_starts_at is not None and new_ends_at is not None:
        _apply_date(occurrence, new_starts_at, new_ends_at)
    record(
        actor,
        "occurrence.postponed",
        f"Postponed {occurrence}",
        occurrence,
        {
            "option": option,
            "new_starts_at": new_starts_at.isoformat() if new_starts_at else None,
            "refund_until": refund_until.isoformat() if refund_until else None,
            "refund_percent": refund_percent,
        },
    )
    emit("occurrence.postponed", {"occurrence_id": str(occurrence.pk), "plan_id": str(plan.pk)})
    return plan


@transaction.atomic
def set_new_date(
    occurrence_id: UUID,
    actor: User,
    new_starts_at: datetime,
    new_ends_at: datetime,
    now: datetime | None = None,
) -> Postponement:
    """Give a postponed showing its new date. It keeps its ID, seats and tickets.

    Args:
        occurrence_id: Primary key of the showing (occurrence).
        actor: The staff user doing this (recorded in the audit log).
        new_starts_at: New start time, or None while the date is still to be announced.
        new_ends_at: New end time, or None while the date is still to be announced.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The postponement record, now with its new date.
    """
    now = now or db_now()
    occurrence = _locked(occurrence_id)
    plan = occurrence.postponements.first()
    if occurrence.status != Occurrence.POSTPONED or plan is None:
        raise BookingError("not_postponed", "This date is not waiting for a new date.", status=409)
    _check_dates(new_starts_at, new_ends_at, now)
    _apply_date(occurrence, new_starts_at, new_ends_at)
    plan.new_starts_at, plan.new_ends_at = new_starts_at, new_ends_at
    plan.save(update_fields=["new_starts_at", "new_ends_at", "updated_at"])
    PostponementNotice.objects.bulk_create(
        PostponementNotice(postponement=plan, order=order, kind=PostponementNotice.DATE_SET)
        for order in Order.objects.filter(occurrence=occurrence, status=Order.PAID)
    )
    record(
        actor,
        "occurrence.new_date_set",
        f"New date for {occurrence}",
        occurrence,
        {"new_starts_at": new_starts_at.isoformat()},
    )
    return plan


def send_notices(
    plan_id: UUID,
    kind: str = PostponementNotice.ANNOUNCED,
    limit: int | None = None,
    now: datetime | None = None,
) -> int:
    """Email buyers about a postponement, one at a time. Returns how many were sent.

    Each notice is marked sent before its email goes out, so a run that stops halfway and starts
    again never emails anyone twice. An email that fails puts the buyer on the call list.

    Args:
        plan_id: Primary key of the postponement the notices belong to.
        kind: Which notice to send: "announced" or "date_set".
        limit: Most orders to handle in this batch.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Number of emails sent in this batch.
    """
    now = now or db_now()
    sent = 0
    waiting = PostponementNotice.objects.filter(
        postponement_id=plan_id, kind=kind, sent_at__isnull=True, failed_at__isnull=True
    )
    for notice_id in list(waiting.order_by("pk").values_list("pk", flat=True)[:limit]):
        with transaction.atomic():
            notice = (
                PostponementNotice.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("order__contact", "postponement__occurrence__event")
                .filter(pk=notice_id, sent_at__isnull=True, failed_at__isnull=True)
                .first()
            )
            if notice is None:  # pragma: no cover - another worker has it
                continue
            notice.sent_at = now
            notice.save(update_fields=["sent_at", "updated_at"])
        try:
            emails.notify_postponed(notice)
        except _SEND_ERRORS:
            logger.warning("postponement email failed", extra={"notice_id": str(notice.pk)})
            PostponementNotice.objects.filter(pk=notice.pk).update(sent_at=None, failed_at=now)
        else:
            sent += 1
    return sent


def call_list(occurrence_id: UUID) -> list[dict[str, Any]]:
    """Buyers whose postponement email failed, so staff can phone them.

    Args:
        occurrence_id: Primary key of the showing (occurrence).

    Returns:
        One dict per buyer to phone (order reference, email, name).
    """
    notices = (
        PostponementNotice.objects.filter(
            postponement__occurrence_id=occurrence_id, failed_at__isnull=False
        )
        .select_related("order__contact")
        .order_by("failed_at")
    )
    return [
        {
            "order_id": str(n.order_id),
            "reference": n.order.reference,
            "email": n.order.contact.email if n.order.contact else "",
            "name": n.order.holder_name or (n.order.contact.name if n.order.contact else ""),
            "failed_at": n.failed_at,
            "kind": n.kind,
        }
        for n in notices
    ]


def unfinished_work() -> dict[str, list[UUID]]:
    """Cancellations, start-overs and email batches that stopped before the end.

    Returns:
        A dict of showing IDs per kind of unfinished job.
    """
    cancelled = list(
        Occurrence.objects.filter(
            status=Occurrence.CANCELLED,
            orders__status=Order.PAID,
            orders__items__cancelled_at__isnull=True,
        )
        .distinct()
        .values_list("pk", flat=True)
    )
    start_overs = [
        plan.pk
        for plan in Postponement.objects.filter(option=Postponement.START_OVER)
        if orders_remaining(plan.occurrence_id, plan)
    ]
    notices = list(
        PostponementNotice.objects.filter(sent_at__isnull=True, failed_at__isnull=True)
        .values_list("postponement_id", flat=True)
        .distinct()
    )
    return {"cancelled": cancelled, "start_overs": start_overs, "notices": notices}
