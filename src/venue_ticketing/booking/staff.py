"""Staff endpoints for orders: find, view, resend, correct the email, change a seat."""

from typing import Any, cast
from uuid import UUID

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.catalog import ALLOWED, NEEDS_APPROVAL
from venue_ticketing.access.permissions import APPROVAL_REQUIRED, has_action
from venue_ticketing.access.services import mode_for
from venue_ticketing.accounts.models import User
from venue_ticketing.approvals import services as approvals
from venue_ticketing.approvals.models import ApprovalRequest
from venue_ticketing.audit.services import record
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import refunds, services as payments
from venue_ticketing.payments.models import Refund

from . import corrections, emails
from .models import Order, SeatChange
from .services import BookingError
from .views import order_data

ORDER_RELATIONS = ("contact", "occurrence__event", "occurrence__room__location")


def can_attempt(action: str) -> type[BasePermission]:
    """Let a request through if the action is allowed or needs approval; ``authorise`` decides.

    Args:
        action: Permission action name, for example "order.cancel".

    Returns:
        A permission class that lets allowed and needs-approval roles in.
    """

    class CanAttempt(BasePermission):
        """Refuses signed-out users and roles for whom the action is not allowed at all."""

        def has_permission(self, request: Request, view: APIView) -> bool:
            """Check the signed-in user's mode for the action.

            Args:
                request: The incoming DRF request.
                view: The view being accessed.

            Returns:
                True when the user is signed in and the action is allowed or needs approval.
            """
            user = request.user
            return bool(user and user.is_authenticated) and mode_for(cast(User, user), action) in (
                ALLOWED,
                NEEDS_APPROVAL,
            )

    CanAttempt.__name__ = f"CanAttempt[{action}]"
    return CanAttempt


def authorise(user: User, action: str, approval_id: str | None) -> None:
    """Allow ``action`` now, or spend an approval for it.

    Call inside the action's transaction, so an action that fails does not use up the approval.

    Args:
        user: The signed-in staff user.
        action: Permission action name, for example "order.cancel".
        approval_id: ID of an approved request, needed when the role needs approval; spent here.
    """
    mode = mode_for(user, action)
    if mode == ALLOWED:
        return
    if mode != NEEDS_APPROVAL:
        # Not an approval question at all: this role may never do it.
        raise PermissionDenied("Your role is not allowed to do this.")
    if not approval_id:
        raise PermissionDenied("This action needs a manager's approval.", code=APPROVAL_REQUIRED)
    approval = ApprovalRequest.objects.filter(pk=approval_id).first()
    if approval is None:
        raise PermissionDenied("That approval does not exist.", code=APPROVAL_REQUIRED)
    try:
        approvals.consume(approval, user, action)
    except approvals.ApprovalError as error:
        raise PermissionDenied(str(error), code=APPROVAL_REQUIRED) from error


class StaffView(APIView):
    """Base for staff order endpoints: answers booking errors the way the buyer API does."""

    def handle_exception(self, exc: Exception) -> Response:
        """Turn booking rule violations into answers the screens can act on.

        Args:
            exc: The exception raised while handling the request.

        Returns:
            A 4xx response with code and detail for booking errors; others go to the default
            handler.
        """
        if isinstance(exc, BookingError):
            return Response(
                {"code": exc.code, "detail": exc.detail, "seat_keys": exc.seat_keys},
                status=exc.status,
            )
        return super().handle_exception(exc)


def _order(order_id: UUID) -> Order:
    """Find an order for staff, or raise a 404 booking error.

    Args:
        order_id: Primary key of the order.

    Returns:
        The order with its related rows loaded.
    """
    order = Order.objects.select_related(*ORDER_RELATIONS).filter(pk=order_id).first()
    if order is None:
        raise BookingError("order_not_found", "We could not find that order.", status=404)
    return order


def change_data(change: SeatChange) -> dict[str, Any]:
    """A seat change for the order page.

    Args:
        change: The seat change (SeatChange) concerned.

    Returns:
        A dict with the seat change's seats, difference and state.
    """
    tenant = TenantSettings.load()
    return {
        "id": str(change.pk),
        "old_seat_key": change.old_seat_key,
        "new_seat_key": change.new_seat_key,
        "status": change.status,
        "settlement": change.settlement,
        "difference_minor": change.difference_minor,
        "difference_display": tenant.format_amount(abs(change.difference_minor)),
        "reference": change.reference,
        "hold_expires_at": change.hold_expires_at,
        "done_at": change.done_at,
    }


def refund_data(refund: Refund) -> dict[str, Any]:
    """A refund for the order page and the staff queue.

    Args:
        refund: The refund (Refund) concerned.

    Returns:
        A dict with the refund's amount, route, status and last error.
    """
    return {
        "id": str(refund.pk),
        "order_id": str(refund.order_id),
        "reference": refund.order.reference,
        "route": refund.route,
        "status": refund.status,
        "amount_minor": refund.amount_minor,
        "amount_display": TenantSettings.load().format_amount(refund.amount_minor),
        "reason": refund.reason,
        "seat_keys": refund.seat_keys,
        "attempts": refund.attempts,
        "last_error": refund.last_error,
        "manual_reference": refund.manual_reference,
        "created_at": refund.created_at,
    }


def staff_order_data(order: Order) -> dict[str, Any]:
    """An order with its tickets and seat changes.

    Args:
        order: The order concerned.

    Returns:
        A dict with the order, its tickets, seat changes, refunds and what can still be
        refunded.
    """
    return {
        **order_data(order),
        "marketing_consent": order.marketing_consent,
        "contact_name": order.holder_name or (order.contact.name if order.contact else ""),
        "paid_at": order.paid_at,
        "channel": order.channel,
        "reason": order.reason,
        "sold_by": order.created_by.email if order.created_by else "",
        "print_counts": {
            t.seat_key: t.print_count
            for item in order.items.all()
            for t in item.tickets.all()
            if t.status == "valid"
        },
        "seat_changes": [change_data(c) for c in order.seat_changes.order_by("-created_at")],
        "refunds": [refund_data(r) for r in order.refunds.order_by("created_at")],
        "refundable_minor": refunds.refundable_left(order.pk),
    }


class OrderListView(StaffView):
    """Find orders by reference or email."""

    permission_classes = [has_action("order.view")]

    @extend_schema(operation_id="admin_orders_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """The latest 50 orders, or those matching ``q``.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of order summaries.
        """
        orders = Order.objects.select_related(*ORDER_RELATIONS)
        query = request.query_params.get("q", "").strip()
        if query:
            orders = orders.filter(
                Q(reference__icontains=query) | Q(contact__email__icontains=query.lower())
            )
        tenant = TenantSettings.load()
        return Response(
            [
                {
                    "id": str(o.pk),
                    "reference": o.reference,
                    "email": o.contact.email if o.contact else "",
                    "status": o.status,
                    "total_display": tenant.format_amount(o.total_minor),
                    "event": o.occurrence.event.name,
                    "starts_at": o.occurrence.starts_at,
                    "created_at": o.created_at,
                }
                for o in orders[:50]
            ]
        )


class OrderAdminView(StaffView):
    """One order, with tickets and seat changes."""

    permission_classes = [has_action("order.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, order_id: UUID) -> Response:
        """Return the order.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            The order with its tickets, changes and refunds.
        """
        return Response(staff_order_data(_order(order_id)))


class ResendAdminView(StaffView):
    """Send the tickets again to the order's email."""

    permission_classes = [has_action("order.resend")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Resend the confirmation, and record that staff did.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            A response saying the email was sent again.
        """
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "order.resend", request.data.get("approval_id"))
            order = _order(order_id)
            if order.status != Order.PAID:
                raise BookingError(
                    "order_not_paid", "Tickets are sent once the order is paid.", status=409
                )
            if order.contact is None:
                raise BookingError(
                    "no_email",
                    "This order has no email. Print the tickets or add an email first.",
                    status=409,
                )
            record(user, "order.resent", f"Resent the tickets of order {order.reference}", order)
        emails.send_confirmation(order)
        return Response({"status": "sent"})


class ContactInput(serializers.Serializer[Any]):
    """The corrected email."""

    email = serializers.EmailField()
    approval_id = serializers.UUIDField(required=False)


class ContactAdminView(StaffView):
    """Correct an order's email: new codes, a new link, the old ones stop working."""

    permission_classes = [IsAuthenticated, can_attempt("order.correct_email")]

    @extend_schema(request=ContactInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, order_id: UUID) -> Response:
        """Change the email, then send the new tickets and tell the old address.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            The order with its corrected email.
        """
        data = ContactInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "order.correct_email", _text(data.validated_data.get("approval_id")))
            order, old_email, token = corrections.correct_email(
                order_id, data.validated_data["email"], user
            )
        order = _order(order.pk)
        emails.notify_email_corrected(order, old_email, token)
        return Response(staff_order_data(order))


def _text(value: Any) -> str | None:
    """Turn an optional request value into text or None.

    Args:
        value: The raw value from the request body.

    Returns:
        The value as text, or None when it is empty.
    """
    return str(value) if value else None


class SeatChangeInput(serializers.Serializer[Any]):
    """Which seat moves where, and how a higher price is settled."""

    old_seat = serializers.CharField(max_length=64)
    new_seat = serializers.CharField(max_length=64)
    settle = serializers.ChoiceField(
        choices=["", "desk", "link", "waive"], required=False, default=""
    )
    reference = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    approval_id = serializers.UUIDField(required=False)
    waive_approval_id = serializers.UUIDField(required=False)


class SeatChangeAdminView(StaffView):
    """Change a buyer's seat."""

    permission_classes = [IsAuthenticated, can_attempt("order.change_seat")]

    @extend_schema(request=SeatChangeInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, order_id: UUID) -> Response:
        """Hold the new seat, settle any difference, swap.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order.

        Returns:
            201 with the order and the state of any payment link.
        """
        data = SeatChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "order.change_seat", _text(v.get("approval_id")))
            if v["settle"] == "waive":
                authorise(user, "order.waive_difference", _text(v.get("waive_approval_id")))
            change = corrections.start_seat_change(
                order_id, v["old_seat"], v["new_seat"], user, v["settle"], v["reference"]
            )
        order = _order(order_id)
        body: dict[str, Any] = {"change": change_data(change)}
        if change.status == SeatChange.DONE:
            emails.notify_seat_changed(order)
        else:
            body["payment"] = _send_link(order, change)
        body["order"] = staff_order_data(_order(order_id))
        return Response(body, status=201)


def _send_link(order: Order, change: SeatChange) -> dict[str, str]:
    """Create the payment link for the difference and email it to the buyer.

    Args:
        order: The order being changed.
        change: The seat change waiting for payment of the difference.

    Returns:
        A dict with the payment link state ("sent" or "unavailable").
    """
    try:
        url = payments.start_change_checkout(
            change.pk, f"{settings.PUBLIC_BASE_URL}/site/orders/{order.pk}"
        )
    except payments.PaymentUnavailableError:
        # Free the new seat again; the buyer keeps the old one and staff can try again.
        with transaction.atomic():
            corrections.expire_change(change.pk)
        return {"status": "payment_unavailable"}
    if order.contact is None:
        return {"status": "link_only", "url": url}  # no email: staff hand the link over
    send_mail(
        subject=f"Pay the difference for your new seat, order {order.reference}",
        message=f"Pay here to complete your seat change: {url}",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )
    return {"status": "sent", "url": url}
