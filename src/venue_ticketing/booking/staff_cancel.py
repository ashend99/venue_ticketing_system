"""Staff endpoints for cancelling, refunding and postponing.

Cancelling and refunding are separate actions with separate permissions. "Cancel and refund"
chains them in one request and needs both, so the stricter setting applies. Every approval is
spent inside the action's transaction, so a refused or failed action keeps its approval.
"""

import logging
from typing import Any, cast
from uuid import UUID

from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from kombu.exceptions import OperationalError
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from venue_ticketing.access.catalog import ALLOWED
from venue_ticketing.access.permissions import has_action
from venue_ticketing.access.services import mode_for
from venue_ticketing.accounts.models import User
from venue_ticketing.approvals.models import ApprovalRequest
from venue_ticketing.catalog.models import Event, Occurrence, Postponement
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Refund

from . import emails, flows, removal, showings, tasks
from .models import PostponementNotice
from .services import BookingError
from .staff import StaffView, _order, _text, authorise, can_attempt, refund_data, staff_order_data
from .views import _idempotent

logger = logging.getLogger(__name__)


def _dispatch(task: Any, *args: Any) -> None:
    """Start a background job. If the queue is down, the periodic sweep picks the work up.

    Args:
        task: The Celery task to start.
        args: Positional arguments to pass to the task.
    """
    try:
        task.delay(*args)
    except OperationalError:
        logger.error("could not queue a background job", extra={"task": task.name})


# ---- one order ---------------------------------------------------------------------------------


class CancelInput(serializers.Serializer[Any]):
    """Which tickets to cancel, and whether to refund in the same action."""

    seat_keys = serializers.ListField(
        child=serializers.CharField(max_length=64), required=False, default=list
    )
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    refund = serializers.BooleanField(required=False, default=False)
    refund_minor = serializers.IntegerField(required=False, min_value=0)
    approval_id = serializers.UUIDField(required=False)
    refund_approval_id = serializers.UUIDField(required=False)


class OrderCancelAdminView(StaffView):
    """Cancel some or all tickets of an order, and optionally refund them too."""

    permission_classes = [IsAuthenticated, can_attempt("order.cancel")]

    @extend_schema(request=CancelInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Cancel (and refund). The cancellation stands even if the refund later fails.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            The updated order, or the booking error with its status.
        """
        data = CancelInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "order.cancel", _text(v.get("approval_id")))
            amount: int | None = None
            if v["refund"]:
                authorise(user, "refund.create", _text(v.get("refund_approval_id")))
                amount = v.get("refund_minor")
                if amount is None:
                    amount = flows.default_refund(_order(order_id), v["seat_keys"])
            _, saved = flows.staff_cancel(
                order_id, v["seat_keys"], user, v["reason"], amount, v.get("refund_approval_id")
            )
        refunds.process_all(saved)
        order = _order(order_id)
        emails.notify_cancelled(order)
        return Response(staff_order_data(order))


class RefundInput(serializers.Serializer[Any]):
    """An amount to refund. It is filled in by the screen and may be edited."""

    amount_minor = serializers.IntegerField(min_value=1)
    seat_keys = serializers.ListField(
        child=serializers.CharField(max_length=64), required=False, default=list
    )
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    approval_id = serializers.UUIDField(required=False)


class OrderRefundAdminView(StaffView):
    """A refund on its own. It does not cancel anything."""

    permission_classes = [IsAuthenticated, can_attempt("refund.create")]

    @extend_schema(request=RefundInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Save the refund, then send it. An Idempotency-Key makes a double click refund once.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            201 with the updated order, or the booking error with its status.
        """
        data = RefundInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)

        def run() -> Response:
            """Save and send the refund inside one transaction.

            Returns:
                201 with the updated order, or the booking error with its status.
            """
            try:
                with transaction.atomic():
                    authorise(user, "refund.create", _text(v.get("approval_id")))
                    saved = flows.staff_refund(
                        order_id,
                        v["amount_minor"],
                        v["seat_keys"],
                        user,
                        v["reason"],
                        v.get("approval_id"),
                    )
            except BookingError as error:
                return Response(
                    {"code": error.code, "detail": error.detail, "seat_keys": error.seat_keys},
                    status=error.status,
                )
            refunds.process_all(saved)
            return Response(staff_order_data(_order(order_id)), status=201)

        return _idempotent(request, f"refund:{user.pk}:{order_id}", run)


# ---- the refund queue --------------------------------------------------------------------------


class RefundQueueView(StaffView):
    """Refunds that need a person: the provider keeps refusing them."""

    permission_classes = [IsAuthenticated, can_attempt("refund.create")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """The failed refunds, oldest first.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of refunds that need staff attention.
        """
        return Response([refund_data(r) for r in reversed(refunds.queue())])


class RefundRetryView(StaffView):
    """Try a stuck refund again."""

    permission_classes = [IsAuthenticated, can_attempt("refund.create")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, refund_id: UUID) -> Response:
        """Retry with a fresh set of attempts.

        Args:
            request: The incoming DRF request.
            refund_id: Primary key of the refund, taken from the URL.

        Returns:
            The refund after it was put back in the queue.
        """
        status = refunds.retry_by_staff(refund_id, cast(User, request.user))
        refund = Refund.objects.select_related("order").get(pk=refund_id)
        return Response({**refund_data(refund), "outcome": status})


class MarkDoneInput(serializers.Serializer[Any]):
    """How the money was paid back by hand."""

    reference = serializers.CharField(max_length=120)
    approval_id = serializers.UUIDField(required=False)


class RefundMarkDoneView(StaffView):
    """Mark a refund as paid some other way, with a reference."""

    permission_classes = [IsAuthenticated, can_attempt("refund.create")]

    @extend_schema(request=MarkDoneInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, refund_id: UUID) -> Response:
        """Record that staff paid it by hand.

        Args:
            request: The incoming DRF request.
            refund_id: Primary key of the refund, taken from the URL.

        Returns:
            The refund, now marked as paid by hand.
        """
        data = MarkDoneInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "refund.create", _text(data.validated_data.get("approval_id")))
            refund = refunds.mark_done_by_hand(refund_id, data.validated_data["reference"], user)
        return Response(refund_data(refund))


# ---- a showing or an event ---------------------------------------------------------------------


class ReasonInput(serializers.Serializer[Any]):
    """A reason and, when the role needs one, an approval."""

    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    approval_id = serializers.UUIDField(required=False)


def _progress_data(occurrence_id: UUID) -> dict[str, Any]:
    """Build the progress answer for a showing.

    Args:
        occurrence_id: Primary key of the showing.

    Returns:
        A dict with the showing ID, its status and the order progress counts.
    """
    occurrence = Occurrence.objects.get(pk=occurrence_id)
    plan = occurrence.postponements.first()
    start_over = plan if plan and plan.option == Postponement.START_OVER else None
    return {
        "occurrence_id": str(occurrence_id),
        "status": occurrence.status,
        **showings.progress(occurrence_id, start_over),
    }


class OccurrenceCancelAdminView(StaffView):
    """Cancel one showing: sales stop, then its orders are cancelled in batches."""

    permission_classes = [IsAuthenticated, can_attempt("occurrence.cancel")]

    @extend_schema(request=ReasonInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Stop sales, then queue the cancellations. Refunds are a separate action.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            The progress of the cancellation (total and remaining orders).
        """
        data = ReasonInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "occurrence.cancel", _text(data.validated_data.get("approval_id")))
            showings.cancel_occurrence(occurrence_id, user, data.validated_data["reason"])
        _dispatch(tasks.run_cancellation, str(occurrence_id))
        return Response(_progress_data(occurrence_id))


class EventCancelAdminView(StaffView):
    """Cancel a whole event: every showing that is on sale or postponed."""

    permission_classes = [IsAuthenticated, can_attempt("occurrence.cancel")]

    @extend_schema(request=ReasonInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, event_id: UUID) -> Response:
        """Cancel each showing, then queue the cancellations.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event.

        Returns:
            The IDs of the cancelled showings.
        """
        data = ReasonInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        if not Event.objects.filter(pk=event_id).exists():
            raise BookingError("not_found", "We could not find that event.", status=404)
        with transaction.atomic():
            authorise(user, "occurrence.cancel", _text(data.validated_data.get("approval_id")))
            ids = showings.cancel_event(event_id, user, data.validated_data["reason"])
        for occurrence_id in ids:
            _dispatch(tasks.run_cancellation, str(occurrence_id))
        return Response({"occurrences": [_progress_data(i) for i in ids]})


class RemoveInput(serializers.Serializer[Any]):
    """What happens to sold tickets when a published event is removed."""

    tickets = serializers.ChoiceField(choices=list(removal.CHOICES))
    approval_id = serializers.UUIDField(required=False)


class EventRemovalView(StaffView):
    """Remove a published event. Owners may; others need the owner's approval."""

    permission_classes = [IsAuthenticated, can_attempt("event.delete")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, event_id: UUID) -> Response:
        """What removing would affect.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event.

        Returns:
            Whether it was published, and the upcoming showings and sold tickets.
        """
        return Response(removal.summary(event_id))

    @extend_schema(request=RemoveInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, event_id: UUID) -> Response:
        """Remove the event, then queue any cancelling and refunding.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event.

        Returns:
            The IDs of the cancelled showings.
        """
        data = RemoveInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        tickets = data.validated_data["tickets"]
        approval_id = _text(data.validated_data.get("approval_id"))
        with transaction.atomic():
            authorise(user, "event.delete", approval_id)
            # An approval is for one event and one choice, not for whatever is removed next.
            if approval_id and mode_for(user, "event.delete") != ALLOWED:
                payload = ApprovalRequest.objects.get(pk=approval_id).payload
                if payload != {"event_id": str(event_id), "tickets": tickets}:
                    raise PermissionDenied("That approval is for something else.")
            cancelled = removal.remove_event(event_id, user, tickets)
        if tickets == removal.REFUND:
            _dispatch(tasks.finish_removal, str(event_id))
        else:
            for occurrence_id in cancelled:
                _dispatch(tasks.run_cancellation, str(occurrence_id))
        return Response({"occurrences": [str(i) for i in cancelled]})


class OccurrenceProgressView(StaffView):
    """How far the cancellation or start-over of a showing has got."""

    permission_classes = [has_action("order.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """Orders done and still waiting.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            The cancellation progress (total and remaining orders).
        """
        if not Occurrence.objects.filter(pk=occurrence_id).exists():
            raise BookingError("not_found", "We could not find that date.", status=404)
        return Response(_progress_data(occurrence_id))


class OccurrenceRefundAdminView(StaffView):
    """Refund every seat cancelled because the showing was cancelled."""

    permission_classes = [IsAuthenticated, can_attempt("refund.create")]

    @extend_schema(request=ReasonInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Separate from cancelling. Safe to press again: nobody is refunded twice.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            A dict with the number of refunds started.
        """
        data = ReasonInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        approval_id = data.validated_data.get("approval_id")
        with transaction.atomic():
            authorise(user, "refund.create", _text(approval_id))
        made = showings.refund_showing(occurrence_id, user, approval_id)
        return Response({"refunds": made})


# ---- postponing --------------------------------------------------------------------------------


class PostponeInput(serializers.Serializer[Any]):
    """The postponement plan: what happens to tickets, and the new date if it is known."""

    option = serializers.ChoiceField(choices=[value for value, _ in Postponement.OPTIONS])
    new_starts_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    new_ends_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    refund_until = serializers.DateTimeField(required=False, allow_null=True, default=None)
    refund_percent = serializers.IntegerField(
        required=False, min_value=0, max_value=100, default=100
    )
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    approval_id = serializers.UUIDField(required=False)


def plan_data(plan: Postponement) -> dict[str, Any]:
    """A postponement plan.

    Args:
        plan: The postponement record to describe.

    Returns:
        A dict with the postponement's option, dates, refund offer and message.
    """
    return {
        "id": str(plan.pk),
        "option": plan.option,
        "old_starts_at": plan.old_starts_at,
        "new_starts_at": plan.new_starts_at,
        "new_ends_at": plan.new_ends_at,
        "refund_until": plan.refund_until,
        "refund_percent": plan.refund_percent,
        "message": plan.message,
        "created_at": plan.created_at,
    }


class OccurrencePostponeAdminView(StaffView):
    """Announce a postponement. The approver approves the whole plan, refund offer included."""

    permission_classes = [IsAuthenticated, can_attempt("occurrence.postpone")]

    @extend_schema(request=PostponeInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Mark it postponed, then email buyers and (for start over) cancel and refund.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            201 with the postponement plan.
        """
        data = PostponeInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "occurrence.postpone", _text(v.get("approval_id")))
            plan = showings.announce_postponement(
                occurrence_id,
                user,
                v["option"],
                v["new_starts_at"],
                v["new_ends_at"],
                v["refund_until"],
                v["refund_percent"],
                v["message"],
            )
        if plan.option == Postponement.START_OVER:
            _dispatch(tasks.run_cancellation, str(occurrence_id), str(plan.pk))
        _dispatch(tasks.send_postponement_notices, str(plan.pk))
        return Response({"plan": plan_data(plan), **_progress_data(occurrence_id)}, status=201)


class NewDateInput(serializers.Serializer[Any]):
    """The new date for a postponed showing."""

    new_starts_at = serializers.DateTimeField()
    new_ends_at = serializers.DateTimeField()
    approval_id = serializers.UUIDField(required=False)


class OccurrenceNewDateAdminView(StaffView):
    """Give a postponed showing its new date. Sales resume."""

    permission_classes = [IsAuthenticated, can_attempt("occurrence.postpone")]

    @extend_schema(request=NewDateInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Move the showing and tell buyers.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            The postponement plan, now with its new date.
        """
        data = NewDateInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "occurrence.postpone", _text(v.get("approval_id")))
            plan = showings.set_new_date(occurrence_id, user, v["new_starts_at"], v["new_ends_at"])
        _dispatch(tasks.send_postponement_notices, str(plan.pk), PostponementNotice.DATE_SET)
        return Response({"plan": plan_data(plan), **_progress_data(occurrence_id)})


class PostponementDetailView(StaffView):
    """The latest plan for a showing, with email progress and the call list."""

    permission_classes = [has_action("order.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """The plan, how many emails went out, and who needs a phone call.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            A dict with the plan, emails sent and waiting, and the call list.
        """
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            raise BookingError("not_found", "We could not find that date.", status=404)
        plan = occurrence.postponements.first()
        if plan is None:
            return Response({"plan": None, "call_list": []})
        notices = PostponementNotice.objects.filter(postponement=plan)
        return Response(
            {
                "plan": plan_data(plan),
                "emails_sent": notices.filter(sent_at__isnull=False).count(),
                "emails_waiting": notices.filter(
                    sent_at__isnull=True, failed_at__isnull=True
                ).count(),
                "call_list": showings.call_list(occurrence_id),
                **_progress_data(occurrence_id),
            }
        )


class CallListView(StaffView):
    """Buyers whose postponement email failed."""

    permission_classes = [has_action("order.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """The call list.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence).

        Returns:
            The buyers to phone, one entry per order.
        """
        return Response(showings.call_list(occurrence_id))
