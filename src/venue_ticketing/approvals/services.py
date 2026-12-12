"""Rules for approval requests."""

from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from venue_ticketing.access.catalog import ACTIONS_BY_KEY, ALLOWED, NEEDS_APPROVAL
from venue_ticketing.access.services import mode_for
from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record

from .models import ApprovalRequest, ApprovalStatus


class ApprovalError(Exception):
    """A request that the approval rules do not allow."""


def request_approval(
    requester: User,
    action: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> ApprovalRequest:
    """Ask for approval to do ``action``. Only valid when the requester's mode is needs approval.

    Args:
        requester: The staff user asking.
        action: The action they want to do.
        summary: Short plain-language description of what will be done.
        payload: Extra details saved with the request.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The new pending request.
    """
    now = now or timezone.now()
    spec = ACTIONS_BY_KEY.get(action)
    if spec is None:
        raise ApprovalError("Unknown action.")
    if mode_for(requester, action) != NEEDS_APPROVAL:
        raise ApprovalError("This action does not need approval for you.")
    with transaction.atomic():
        approval = ApprovalRequest.objects.create(
            requester=requester,
            action=action,
            summary=summary.strip()[:300],
            payload=payload or {},
            expires_at=now + timedelta(days=settings.APPROVAL_PENDING_DAYS),
        )
        record(requester, "approval.requested", f"Asked to: {spec.label}", approval)
    return approval


def _lock(approval: ApprovalRequest) -> ApprovalRequest:
    """Re-read the request with a row lock, so two people cannot decide it at once.

    Args:
        approval: The request to re-read.

    Returns:
        The request, locked for update.
    """
    return ApprovalRequest.objects.select_for_update().get(pk=approval.pk)


def _expire_if_late(approval: ApprovalRequest, now: datetime) -> None:
    """Turn a pending request, or an unused approval, that ran out of time into ``expired``.

    Args:
        approval: The request to check.
        now: The current time; passed in by tests, otherwise read from the clock.
    """
    late_pending = approval.status == ApprovalStatus.PENDING and approval.expires_at <= now
    late_approved = (
        approval.status == ApprovalStatus.APPROVED
        and approval.valid_until is not None
        and approval.valid_until <= now
    )
    if late_pending or late_approved:
        approval.status = ApprovalStatus.EXPIRED
        approval.save(update_fields=["status", "updated_at"])


def _decide(
    approval: ApprovalRequest, approver: User, status: str, note: str, now: datetime
) -> ApprovalRequest:
    """Record an approval or rejection, refusing late, own or unauthorised decisions.

    Args:
        approval: The approval request concerned.
        approver: The staff user deciding.
        status: The new status: approved or rejected.
        note: Optional note from the decider.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The request after the decision.
    """
    problem = ""
    with transaction.atomic():
        approval = _lock(approval)
        _expire_if_late(approval, now)
        if approval.status != ApprovalStatus.PENDING:
            problem = f"This request is already {approval.status}."
        elif approval.requester_id == approver.pk:
            problem = "You cannot decide your own request."
        elif mode_for(approver, approval.action) != ALLOWED:
            problem = "You are not allowed to approve this kind of request."
        else:
            approval.status = status
            approval.decided_by = approver
            approval.decided_at = now
            approval.decision_note = note.strip()[:300]
            if status == ApprovalStatus.APPROVED:
                approval.valid_until = now + timedelta(hours=settings.APPROVAL_VALID_HOURS)
            approval.save()
            record(approver, f"approval.{status}", approval.summary, approval)
    # Raised after the transaction ends, so an expiry noticed above is still saved.
    if problem:
        raise ApprovalError(problem)
    return approval


def approve(
    approval: ApprovalRequest, approver: User, note: str = "", now: datetime | None = None
) -> ApprovalRequest:
    """Approve a pending request. The approval then stays usable for a limited time.

    Args:
        approval: The approval request concerned.
        approver: The staff user deciding the request.
        note: Optional note from the person deciding.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The approved request.
    """
    return _decide(approval, approver, ApprovalStatus.APPROVED, note, now or timezone.now())


def reject(
    approval: ApprovalRequest, approver: User, note: str = "", now: datetime | None = None
) -> ApprovalRequest:
    """Reject a pending request.

    Args:
        approval: The approval request concerned.
        approver: The staff user deciding the request.
        note: Optional note from the person deciding.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The rejected request.
    """
    return _decide(approval, approver, ApprovalStatus.REJECTED, note, now or timezone.now())


def cancel(approval: ApprovalRequest, user: User, now: datetime | None = None) -> ApprovalRequest:
    """Let the requester withdraw their own pending request.

    Args:
        approval: The approval request concerned.
        user: The requester; only they may withdraw it.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The withdrawn request.
    """
    now = now or timezone.now()
    problem = ""
    with transaction.atomic():
        approval = _lock(approval)
        _expire_if_late(approval, now)
        if approval.requester_id != user.pk:
            problem = "Only the person who asked can withdraw a request."
        elif approval.status != ApprovalStatus.PENDING:
            problem = f"This request is already {approval.status}."
        else:
            approval.status = ApprovalStatus.CANCELLED
            approval.save(update_fields=["status", "updated_at"])
            record(user, "approval.cancelled", approval.summary, approval)
    if problem:
        raise ApprovalError(problem)
    return approval


def consume(
    approval: ApprovalRequest, user: User, action: str, now: datetime | None = None
) -> ApprovalRequest:
    """Use an approval to carry out its action, once.

    Call this inside the transaction that performs the action. It checks that the approval is for
    this action, belongs to the same person, is approved, is still in date and has not been used,
    then marks it used.

    Args:
        approval: The approval request concerned.
        user: The staff user carrying out the action.
        action: The action being done; it must match the request.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The request, now marked as used.
    """
    now = now or timezone.now()
    approval = _lock(approval)
    _expire_if_late(approval, now)
    if approval.requester_id != user.pk or approval.action != action:
        raise ApprovalError("This approval is not for that action.")
    if approval.status != ApprovalStatus.APPROVED:
        raise ApprovalError(f"This request is {approval.status}, so it cannot be used.")
    approval.status = ApprovalStatus.USED
    approval.used_at = now
    approval.save(update_fields=["status", "used_at", "updated_at"])
    record(user, "approval.used", approval.summary, approval)
    return approval


def expire_stale(now: datetime | None = None) -> int:
    """Mark every request that ran out of time as expired. Returns how many changed.

    Args:
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        Number of requests expired.
    """
    now = now or timezone.now()
    count = 0
    stale = ApprovalRequest.objects.filter(
        status__in=[ApprovalStatus.PENDING, ApprovalStatus.APPROVED]
    )
    for approval in stale:
        before = approval.status
        _expire_if_late(approval, now)
        count += approval.status != before
    return count
