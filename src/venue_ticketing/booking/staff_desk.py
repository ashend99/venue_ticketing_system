"""Staff endpoints for the box office: staff holds, desk and phone sales, reservations, printing.

Permissions follow the role settings. A plain desk sale is never held up for approval. Free
tickets, a changed price, reserving, releasing and converting have their own settings, and every
approval is spent inside the action's transaction, so a refused action keeps its approval.
"""

from typing import Any, cast
from uuid import UUID

from django.db import transaction
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from venue_ticketing.access.catalog import ALLOWED, NEEDS_APPROVAL
from venue_ticketing.access.permissions import feature_on, has_action
from venue_ticketing.access.services import mode_for
from venue_ticketing.accounts.models import User
from venue_ticketing.catalog.models import Occurrence, Reservation
from venue_ticketing.catalog.services import (
    CatalogError,
    availability_string,
    availability_tag,
    db_now,
    sale_status,
    set_staff_sales_open,
)
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.render import qr_svg

from . import desk, emails, reservations, services
from .models import Order
from .services import BookingError
from .staff import StaffView, _order, _text, authorise, staff_order_data
from .views import _checkout, _idempotent, hold_data


def any_of(*actions: str) -> type[BasePermission]:
    """Build a permission class that lets in anyone who may use at least one of the actions.

    Args:
        actions: The permission action keys.

    Returns:
        A permission class for the view.
    """

    class AnyOf(BasePermission):
        """Signed in, with one of the actions allowed or needing approval."""

        def has_permission(self, request: Request, view: Any) -> bool:
            """Check the signed-in user's mode for each action.

            Args:
                request: The incoming DRF request.
                view: The view being accessed.

            Returns:
                True when at least one action is allowed or needs approval.
            """
            user = request.user
            return bool(user and user.is_authenticated) and any(
                mode_for(cast(User, user), a) in (ALLOWED, NEEDS_APPROVAL) for a in actions
            )

    return AnyOf


def _error(error: BookingError) -> Response:
    """Turn a booking error into the answer the screens act on.

    Args:
        error: The booking rule that was broken.

    Returns:
        The error as a response with its status.
    """
    return Response(
        {"code": error.code, "detail": error.detail, "seat_keys": error.seat_keys},
        status=error.status,
    )


# ---- what the box office shows ----------------------------------------------------------------


class ShowingsView(StaffView):
    """The showings staff can sell or reserve for, soonest first."""

    permission_classes = [
        any_of(
            "order.sell_desk", "reservation.create", "reservation.convert", "reservation.release"
        )
    ]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Published and paused showings that have not finished, with their staff sale status.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of showings the box office can choose from.
        """
        now = db_now()
        rows = (
            Occurrence.objects.filter(
                status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED], ends_at__gte=now
            )
            # A removed event's showings may still happen, but nothing more is sold.
            .exclude(event__removed_at__isnull=False)
            .select_related("event", "room__location")
            .order_by("starts_at")[:100]
        )
        return Response(
            [
                {
                    "id": str(o.pk),
                    "event": o.event.name,
                    "room": o.room.name,
                    "location": o.room.location.name,
                    "layout_id": str(o.layout_id),
                    "starts_at": o.starts_at,
                    "sale_status": sale_status(o, now, True),
                    "public_sales_open_at": o.public_sales_open_at,
                    "staff_sales_open_at": o.staff_sales_open_at,
                }
                for o in rows
            ]
        )


class SeatsView(StaffView):
    """The seat map data for one showing as staff see it (reserved seats show as R)."""

    permission_classes = [
        any_of(
            "order.sell_desk", "reservation.create", "reservation.convert", "reservation.release"
        )
    ]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """The availability string and staff sale status.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            The availability string (one letter per seat, reserved shown as R) and its tag.
        """
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            raise BookingError("not_found", "We could not find that date.", status=404)
        now = db_now()
        text = availability_string(occurrence, now, staff=True)
        return Response(
            {
                "occurrence_id": str(occurrence.pk),
                "layout_id": str(occurrence.layout_id),
                "sale_status": sale_status(occurrence, now, True),
                "availability": text,
                "tag": availability_tag(text),
            }
        )


class SeatRangeView(StaffView):
    """Turn "F1 to F4" into the seat keys between them."""

    permission_classes = [
        any_of(
            "order.sell_desk", "reservation.create", "reservation.convert", "reservation.release"
        )
    ]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """The keys of every seat from ``first`` to ``last`` in the layout's seat order.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            A dict with the list of seat keys.
        """
        first = request.query_params.get("first", "").strip()
        last = request.query_params.get("last", "").strip() or first
        return Response({"seat_keys": reservations.seat_range(occurrence_id, first, last)})


# ---- staff holds -------------------------------------------------------------------------------


class StaffHoldInput(serializers.Serializer[Any]):
    """Seats to hold for the signed-in staff member."""

    occurrence = serializers.UUIDField()
    seat_keys = serializers.ListField(child=serializers.CharField(max_length=64))
    # Optional: the price option picked for each seat, by seat key.
    tiers = serializers.DictField(child=serializers.UUIDField(), required=False)


class StaffHoldView(StaffView):
    """Create a staff hold, or read the staff member's running one."""

    permission_classes = [feature_on("desk_sales"), has_action("order.sell_desk")]

    @extend_schema(request=StaffHoldInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Hold seats for the staff member, replacing their earlier hold.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the hold and its time left.
        """
        data = StaffHoldInput(data=request.data)
        data.is_valid(raise_exception=True)
        hold = desk.staff_hold(
            cast(User, request.user),
            data.validated_data["occurrence"],
            data.validated_data["seat_keys"],
            tiers=data.validated_data.get("tiers"),
        )
        return Response(hold_data(hold), status=201)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """The staff member's running hold, or 404.

        Args:
            request: The incoming DRF request.

        Returns:
            The hold with its seats and time left.
        """
        hold = services.active_hold(cast(User, request.user).pk)
        if hold is None:
            raise BookingError("not_found", "You have no seats on hold.", status=404)
        return Response(hold_data(hold))


class StaffHoldDetailView(StaffView):
    """Give a staff hold back early."""

    permission_classes = [feature_on("desk_sales"), has_action("order.sell_desk")]

    @extend_schema(responses={204: None})
    def delete(self, request: Request, hold_id: UUID) -> Response:
        """Release the seats of the staff member's own hold.

        Args:
            request: The incoming DRF request.
            hold_id: Primary key of the hold, taken from the URL.

        Returns:
            An empty 204 response.
        """
        services.release_hold(hold_id, cast(User, request.user).pk)
        return Response(status=204)


# ---- selling -----------------------------------------------------------------------------------


class SaleInput(serializers.Serializer[Any]):
    """A desk or phone sale of the staff member's held seats."""

    hold = serializers.UUIDField()
    method = serializers.ChoiceField(choices=list(desk.METHODS))
    channel = serializers.ChoiceField(choices=[Order.DESK, Order.PHONE], default=Order.DESK)
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    reference = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    prices = serializers.DictField(
        child=serializers.IntegerField(min_value=0), required=False, default=dict
    )
    approval_id = serializers.UUIDField(required=False)


def _sale_response(sale: desk.Sale) -> Response:
    """The answer after a sale. A payment link is made now, after the commit.

    Args:
        sale: The finished sale.

    Returns:
        201 with the order and, for a payment link, the link state.
    """
    body: dict[str, Any] = {"payment": "paid"}
    if sale.state == "link_pending":
        body = _checkout(sale.order, sale.token)
        url = body.get("checkout_url")
        if url and sale.order.contact is not None:
            emails.send_payment_link(sale.order, url)
    return Response({"order": staff_order_data(_order(sale.order.pk)), **body}, status=201)


class SaleView(StaffView):
    """Sell the held seats and take payment, in one request."""

    permission_classes = [feature_on("desk_sales"), has_action("order.sell_desk")]

    @extend_schema(request=SaleInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Turn the staff hold into an order and settle it. An Idempotency-Key makes a retry safe.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the order and the payment state, or the booking error with its status.
        """
        data = SaleInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)

        def run() -> Response:
            """Check the extra permissions, then make the sale in one transaction.

            Returns:
                201 with the order, or the booking error with its status.
            """
            try:
                with transaction.atomic():
                    if v["method"] == desk.FREE:
                        authorise(user, "order.complimentary", _text(v.get("approval_id")))
                    elif v["prices"]:
                        authorise(user, "order.discount", _text(v.get("approval_id")))
                    sale = desk.complete_sale(
                        user,
                        v["hold"],
                        method=v["method"],
                        channel=v["channel"],
                        email=v["email"] or None,
                        name=v["name"],
                        reference=v["reference"],
                        reason=v["reason"],
                        prices=v["prices"] or None,
                    )
            except BookingError as error:
                return _error(error)
            return _sale_response(sale)

        return _idempotent(request, f"sale:{user.pk}", run)


# ---- reservations ------------------------------------------------------------------------------


class ReserveInput(serializers.Serializer[Any]):
    """Seats to keep for a named person."""

    occurrence = serializers.UUIDField()
    seat_keys = serializers.ListField(child=serializers.CharField(max_length=64))
    holder_name = serializers.CharField(max_length=200)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    ends_at = serializers.DateTimeField()
    approval_id = serializers.UUIDField(required=False)


class ReservationListView(StaffView):
    """List reservations, or make one."""

    permission_classes = [
        feature_on("reservations"),
        any_of("reservation.create", "reservation.convert", "reservation.release"),
    ]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Reservations, active ones first. Filter with ``status`` and ``occurrence``.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of reservations with the seats still kept.
        """
        rows = Reservation.objects.select_related("occurrence__event", "created_by")
        status = request.query_params.get("status", Reservation.ACTIVE)
        if status != "all":
            rows = rows.filter(status=status)
        occurrence = request.query_params.get("occurrence")
        if occurrence:
            rows = rows.filter(occurrence_id=occurrence)
        return Response([reservations.reservation_data(r) for r in rows.order_by("ends_at")[:200]])

    @extend_schema(request=ReserveInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Reserve seats for a named person, before or after the date is published.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the reservation, or the booking error with its status.
        """
        data = ReserveInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "reservation.create", _text(v.get("approval_id")))
            reservation = reservations.reserve(
                user, v["occurrence"], v["seat_keys"], v["holder_name"], v["ends_at"], v["note"]
            )
        reservation = Reservation.objects.select_related("occurrence__event", "created_by").get(
            pk=reservation.pk
        )
        return Response(reservations.reservation_data(reservation), status=201)


class ReleaseInput(serializers.Serializer[Any]):
    """Which seats to release; none named means all of them."""

    seat_keys = serializers.ListField(
        child=serializers.CharField(max_length=64), required=False, allow_null=True, default=None
    )
    approval_id = serializers.UUIDField(required=False)


class ReservationReleaseView(StaffView):
    """Give reserved seats back to sale."""

    permission_classes = [feature_on("reservations"), IsAuthenticated]

    @extend_schema(request=ReleaseInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, reservation_id: UUID) -> Response:
        """Release all the seats of a reservation, or only the ones named.

        Args:
            request: The incoming DRF request.
            reservation_id: Primary key of the reservation, taken from the URL.

        Returns:
            The reservation after the release.
        """
        data = ReleaseInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        with transaction.atomic():
            authorise(user, "reservation.release", _text(v.get("approval_id")))
            reservation = reservations.release(user, reservation_id, v["seat_keys"])
        reservation = Reservation.objects.select_related("occurrence__event", "created_by").get(
            pk=reservation.pk
        )
        return Response(reservations.reservation_data(reservation))


class ConvertInput(serializers.Serializer[Any]):
    """Turn reserved seats into paid or free tickets."""

    method = serializers.ChoiceField(choices=list(desk.METHODS))
    seat_keys = serializers.ListField(
        child=serializers.CharField(max_length=64), required=False, allow_null=True, default=None
    )
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    reference = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    prices = serializers.DictField(
        child=serializers.IntegerField(min_value=0), required=False, default=dict
    )
    approval_id = serializers.UUIDField(required=False)
    extra_approval_id = serializers.UUIDField(required=False)


class ReservationConvertView(StaffView):
    """Turn a reservation into an order. Converting twice makes one set of tickets."""

    permission_classes = [feature_on("reservations"), IsAuthenticated]

    @extend_schema(request=ConvertInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, reservation_id: UUID) -> Response:
        """Convert the reserved seats, with an Idempotency-Key making a retry safe.

        Args:
            request: The incoming DRF request.
            reservation_id: Primary key of the reservation, taken from the URL.

        Returns:
            201 with the order and the payment state, or the booking error with its status.
        """
        data = ConvertInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)

        def run() -> Response:
            """Check the permissions, then convert in one transaction.

            Returns:
                201 with the order, or the booking error with its status.
            """
            try:
                with transaction.atomic():
                    authorise(user, "reservation.convert", _text(v.get("approval_id")))
                    # A free order or a changed price also needs its own permission.
                    if v["method"] == desk.FREE:
                        authorise(user, "order.complimentary", _text(v.get("extra_approval_id")))
                    elif v["prices"]:
                        authorise(user, "order.discount", _text(v.get("extra_approval_id")))
                    sale = desk.convert_reservation(
                        user,
                        reservation_id,
                        method=v["method"],
                        seat_keys=v["seat_keys"],
                        email=v["email"] or None,
                        name=v["name"],
                        reference=v["reference"],
                        reason=v["reason"],
                        prices=v["prices"] or None,
                    )
            except BookingError as error:
                return _error(error)
            return _sale_response(sale)

        return _idempotent(request, f"convert:{user.pk}:{reservation_id}", run)


# ---- staff sales before the public ------------------------------------------------------------


class StaffSalesInput(serializers.Serializer[Any]):
    """When staff sales open; null opens them with the public."""

    staff_sales_open_at = serializers.DateTimeField(allow_null=True)
    approval_id = serializers.UUIDField(required=False)


class StaffSalesOpenView(StaffView):
    """Open staff sales early. One approval covers the showing."""

    permission_classes = [feature_on("desk_sales"), IsAuthenticated]

    @extend_schema(request=StaffSalesInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Set the time staff sales open for this showing.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            The staff opening time, the public opening time and the staff sale status.
        """
        data = StaffSalesInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            raise BookingError("not_found", "We could not find that date.", status=404)
        try:
            with transaction.atomic():
                authorise(user, "occurrence.open_staff_sales", _text(v.get("approval_id")))
                occurrence = set_staff_sales_open(user, occurrence, v["staff_sales_open_at"])
        except CatalogError as error:
            raise BookingError("sales_times_invalid", str(error)) from error
        return Response(
            {
                "staff_sales_open_at": occurrence.staff_sales_open_at,
                "public_sales_open_at": occurrence.public_sales_open_at,
                "sale_status": sale_status(occurrence, None, True),
            }
        )


# ---- printed tickets ---------------------------------------------------------------------------


class PrintInput(serializers.Serializer[Any]):
    """Print the order's tickets, optionally with new codes."""

    reissue = serializers.BooleanField(required=False, default=False)


class PrintTicketsView(StaffView):
    """Prepare an order's tickets for printing, and count the print."""

    permission_classes = [feature_on("desk_sales"), has_action("order.sell_desk")]

    @extend_schema(request=PrintInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """The paper size, the showing and each ticket. A reprint is allowed and counted.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            What the print page needs to draw the tickets.
        """
        data = PrintInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(
            desk.print_tickets(cast(User, request.user), order_id, data.validated_data["reissue"])
        )


class StaffTicketQrView(StaffView):
    """One ticket's QR code for the print page, for staff who may see orders."""

    permission_classes = [has_action("order.view")]

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request: Request, order_id: UUID, ticket_id: UUID) -> HttpResponse:
        """The QR image of a ticket of this order.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.
            ticket_id: Primary key of the ticket, taken from the URL.

        Returns:
            The ticket's QR code as an SVG image.
        """
        ticket = Ticket.objects.filter(pk=ticket_id, order_item__order_id=order_id).first()
        if ticket is None:
            raise BookingError("not_found", "We could not find that ticket.", status=404)
        return HttpResponse(qr_svg(ticket.token), content_type="image/svg+xml")
