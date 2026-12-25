"""Buyer-facing endpoints: availability, holds, orders, tickets and find-my-tickets."""

import json
import secrets
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.catalog.services import (
    availability_string,
    availability_tag,
    db_now,
    price_options,
    sale_status,
)
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import services as payments
from venue_ticketing.payments.models import Refund
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.render import order_pdf, qr_svg

from . import access, emails, flows, services
from .models import Contact, Hold, IdempotencyRecord, Order, OrderCode, TicketListLink
from .services import BookingError, hash_token


class Public(APIView):
    """Base for buyer endpoints: no sign-in, so no CSRF; guarded by cookie and rate limit."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    def handle_exception(self, exc: Exception) -> Response:
        """Turn booking rule violations into answers the frontend can act on.

        Args:
            exc: The exception raised while handling the request.

        Returns:
            A 4xx response carrying code, detail and any seat keys; other errors go to the
            default handler.
        """
        if isinstance(exc, BookingError):
            return Response(
                {"code": exc.code, "detail": exc.detail, "seat_keys": exc.seat_keys},
                status=exc.status,
            )
        return super().handle_exception(exc)


def _occurrence(occurrence_id: UUID) -> Occurrence:
    """Find a showing, or raise a 404 booking error.

    Args:
        occurrence_id: Primary key of the showing to look up.

    Returns:
        The showing with that ID.
    """
    occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
    if occurrence is None:
        raise BookingError("not_found", "We could not find that date.", status=404)
    return occurrence


# ---- availability and quote ------------------------------------------------------------------


class AvailabilityView(Public):
    """The status of every seat for one date, as one compact string. Display only."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "browse"

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """Cached for two seconds however many buyers are watching; tagged by a hash.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            A response with the seat availability string, sale status and a cache tag.
        """
        occurrence = _occurrence(occurrence_id)
        status_now = sale_status(occurrence)
        body: dict[str, Any] = {
            "sale_status": status_now,
            "package_version": occurrence.package_version,
            "public_sales_open_at": occurrence.public_sales_open_at,
        }
        # Before sales open, or for a draft, no seat statuses are sent.
        if status_now in ("on_sale", "paused", "closed"):
            key = f"availability:{occurrence.pk}"
            cached = cache.get(key)
            if cached is None:
                string = availability_string(occurrence)
                cached = {"availability": string, "tag": availability_tag(string)}
                cache.set(key, cached, 2)
            body.update(cached)
            if request.headers.get("If-None-Match") == f'"{cached["tag"]}"':
                return Response(status=304)
        response = Response(body)
        if "tag" in body:
            response["ETag"] = f'"{body["tag"]}"'
        return response


class QuoteInput(serializers.Serializer[Any]):
    """Seat keys to price."""

    seat_keys = serializers.ListField(child=serializers.CharField(max_length=64), max_length=50)
    # Optional: the price option picked for each seat, by seat key. Others use the default.
    tiers = serializers.DictField(child=serializers.UUIDField(), required=False)


class QuoteView(Public):
    """The exact price of chosen seats. Nothing is saved."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "browse"

    @extend_schema(request=QuoteInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: UUID) -> Response:
        """Price the seats.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            A response with the locked price of each requested seat and the total.
        """
        data = QuoteInput(data=request.data)
        data.is_valid(raise_exception=True)
        quote = services.quote(
            _occurrence(occurrence_id),
            data.validated_data["seat_keys"],
            data.validated_data.get("tiers"),
        )
        tenant = TenantSettings.load()
        return Response(
            {
                "items": [
                    {**i, "price_display": tenant.format_amount(i["price_minor"])}
                    for i in quote.items
                ],
                "total_minor": quote.total_minor,
                "total_display": tenant.format_amount(quote.total_minor),
            }
        )


class PricesView(Public):
    """The price options each section offers for one date."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "browse"

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """List the options by section key, default first.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            A map of section key to its price options.
        """
        occurrence = _occurrence(occurrence_id)
        tenant = TenantSettings.load()
        keys = {s.pk: s.key for s in occurrence.layout.sections.all()}
        return Response(
            {
                keys[section_id]: [
                    {
                        "tier_id": str(o["tier_id"]),
                        "name": o["name"],
                        "price_minor": o["price_minor"],
                        "price_display": tenant.format_amount(o["price_minor"]),
                    }
                    for o in options
                ]
                for section_id, options in price_options(occurrence).items()
                if section_id in keys
            }
        )


# ---- idempotency --------------------------------------------------------------------------------


def _idempotent(request: Request, scope: str, run: Any) -> Response:
    """Return the first answer again when the same Idempotency-Key is sent twice.

    Args:
        request: The incoming DRF request.
        scope: Name of the operation, so the same key on two different endpoints does not clash.
        run: Callable that does the real work and returns the response to store and replay.

    Returns:
        The stored response if this key was already used for this scope, otherwise the fresh
        one.
    """
    key = request.headers.get("Idempotency-Key", "")
    if not key:
        return run()
    previous = IdempotencyRecord.objects.filter(scope=scope, key=key[:100]).first()
    if previous is not None:
        return Response(previous.body, status=previous.status_code)
    response: Response = run()
    try:
        with transaction.atomic():
            IdempotencyRecord.objects.create(
                scope=scope,
                key=key[:100],
                status_code=response.status_code,
                body=json.loads(JSONRenderer().render(response.data)),
            )
    except IntegrityError:  # pragma: no cover - only on a true parallel retry
        pass  # a parallel retry stored it first; both answers are equivalent
    return response


# ---- holds --------------------------------------------------------------------------------------


def hold_data(hold: Hold) -> dict[str, Any]:
    """A hold with its locked prices and time left.

    Args:
        hold: The hold being described.

    Returns:
        A dict with the hold's ID, seats, prices and seconds left.
    """
    tenant = TenantSettings.load()
    now = db_now()
    items = list(hold.items.select_related("tier", "occurrence_seat__tier"))
    return {
        "id": str(hold.pk),
        "occurrence_id": str(hold.occurrence_id),
        "status": hold.status,
        "expires_at": hold.expires_at,
        "seconds_left": max(0, int((hold.expires_at - now).total_seconds())),
        "items": [
            {
                "seat_key": i.seat_key,
                "tier": (i.tier or i.occurrence_seat.tier).name,
                "price_minor": i.price_minor,
                "price_display": tenant.format_amount(i.price_minor),
            }
            for i in items
        ],
        "total_minor": sum(i.price_minor for i in items),
        "total_display": tenant.format_amount(sum(i.price_minor for i in items)),
    }


class HoldInput(serializers.Serializer[Any]):
    """Which seats to hold, for which date."""

    occurrence = serializers.UUIDField()
    seat_keys = serializers.ListField(child=serializers.CharField(max_length=64), max_length=50)
    # Optional: the price option picked for each seat, by seat key. Others use the default.
    tiers = serializers.DictField(child=serializers.UUIDField(), required=False)


class HoldCreateView(Public):
    """Hold seats. All or nothing."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "hold"

    @extend_schema(request=HoldInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create the hold, setting the guest cookie on the first one.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new hold, or the booking error code with its status.
        """
        data = HoldInput(data=request.data)
        data.is_valid(raise_exception=True)
        guest_id, is_new = access.ensure_guest(request)

        def run() -> Response:
            """Create the hold, turning booking rule errors into responses.

            Returns:
                201 with the new hold, or the booking error with its status.
            """
            try:
                hold = services.create_hold(
                    guest_id,
                    data.validated_data["occurrence"],
                    data.validated_data["seat_keys"],
                    tiers=data.validated_data.get("tiers"),
                )
            except BookingError as error:
                return Response(
                    {"code": error.code, "detail": error.detail, "seat_keys": error.seat_keys},
                    status=error.status,
                )
            return Response(hold_data(hold), status=201)

        response = _idempotent(request, f"hold:{guest_id}", run)
        if is_new:
            access.set_guest_cookie(response, guest_id)
        return response


class HoldCurrentView(Public):
    """The guest's active hold, so the countdown continues after a refresh."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Return the hold, or 404 when there is none.

        Args:
            request: The incoming DRF request.

        Returns:
            The guest's current hold, or 404.
        """
        guest_id = access.get_guest_id(request)
        hold = services.active_hold(guest_id) if guest_id else None
        if hold is None:
            return Response({"code": "no_hold", "detail": "No active hold."}, status=404)
        return Response(hold_data(hold))


class HoldDetailView(Public):
    """Read or release one hold. Only the guest who made it can."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, hold_id: UUID) -> Response:
        """The hold's state and time left.

        Args:
            request: The incoming DRF request.
            hold_id: Primary key of the hold, taken from the URL.

        Returns:
            The hold's current state and time left.
        """
        guest_id = access.get_guest_id(request)
        hold = Hold.objects.filter(pk=hold_id, guest_id=guest_id).first() if guest_id else None
        if hold is None:
            raise BookingError("not_your_hold", "This hold is not yours.", status=403)
        return Response(hold_data(hold))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, hold_id: UUID) -> Response:
        """Give the seats back early.

        Args:
            request: The incoming DRF request.
            hold_id: Primary key of the hold, taken from the URL.

        Returns:
            An empty 204 response once the seats are released.
        """
        guest_id = access.get_guest_id(request)
        if guest_id is None:
            raise BookingError("not_your_hold", "This hold is not yours.", status=403)
        services.release_hold(hold_id, guest_id)
        return Response(status=204)


# ---- orders -------------------------------------------------------------------------------------


def _cancellation_data(order: Order, tenant: TenantSettings) -> dict[str, Any]:
    """Whether the buyer may cancel on the site, and what they would get back.

    Args:
        order: The order being described or acted on.
        tenant: The tenant settings row (currency, time zone, cancellation policy).

    Returns:
        A dict saying whether on-site cancelling is open, the refund share and amount, and the
        cut-off time.
    """
    quote = flows.site_cancel_quote(order)
    return {
        "available": quote.available,
        "reason": quote.reason,
        "percent": quote.percent,
        "refund_minor": quote.refund_minor,
        "refund_display": tenant.format_amount(quote.refund_minor),
        "cutoff_at": quote.cutoff_at,
    }


def _postponement_data(order: Order, tenant: TenantSettings) -> dict[str, Any] | None:
    """The postponement notice for this order's showing, with any refund on offer.

    Args:
        order: The order being described or acted on.
        tenant: The tenant settings row (currency, time zone, cancellation policy).

    Returns:
        A dict with the new date, message and any refund offer, or None if the showing was not
        postponed.
    """
    plan = order.occurrence.postponements.first()
    if plan is None or not (
        order.occurrence.status == Occurrence.POSTPONED
        or order.occurrence.starts_at == plan.new_starts_at
    ):
        return None
    offer = flows.postponement_offer(order)
    return {
        "option": plan.option,
        "old_starts_at": plan.old_starts_at,
        "new_starts_at": plan.new_starts_at,
        "message": plan.message,
        "refund_offer": None
        if offer is None
        else {
            "until": offer["until"],
            "percent": offer["percent"],
            "refund_minor": offer["refund_minor"],
            "refund_display": tenant.format_amount(offer["refund_minor"]),
        },
    }


def _refunded_data(order: Order, tenant: TenantSettings) -> dict[str, Any]:
    """What has gone back to the buyer, and what is still on its way.

    Args:
        order: The order being described.
        tenant: The tenant settings, used to format money.

    Returns:
        ``returned_display`` and ``pending_display``, each None when there is no such money.
    """
    returned = pending = 0
    for refund in Refund.objects.filter(order=order):
        if refund.status in (Refund.SUCCEEDED, Refund.MANUAL):
            returned += refund.amount_minor
        else:  # waiting, being retried, or waiting for staff
            pending += refund.amount_minor
    return {
        "returned_display": tenant.format_amount(returned) if returned else None,
        "pending_display": tenant.format_amount(pending) if pending else None,
    }


def order_data(order: Order, with_tickets: bool = True) -> dict[str, Any]:
    """An order as the buyer sees it. Tickets (and their codes) only once it is paid.

    Args:
        order: The order being described or acted on.
        with_tickets: Whether to include tickets and their codes (only sensible once paid).

    Returns:
        A dict describing the order, its seats, payment state, cancellation and postponement.
    """
    tenant = TenantSettings.load()
    occurrence = order.occurrence
    data: dict[str, Any] = {
        "id": str(order.pk),
        "reference": order.reference,
        "status": order.status,
        "email": order.contact.email if order.contact else "",
        "total_minor": order.total_minor,
        "total_display": tenant.format_amount(order.total_minor),
        "expires_at": order.expires_at,
        "payment_attempts_left": max(0, settings.MAX_PAYMENT_ATTEMPTS - order.payment_attempts),
        "occurrence": {
            "id": str(occurrence.pk),
            "event": occurrence.event.name,
            "starts_at": occurrence.starts_at,
            "room": occurrence.room.name,
            "location": occurrence.room.location.name,
        },
        "items": [
            {
                "seat_key": i.seat_key,
                "tier": i.tier_name,
                "price_minor": i.price_minor,
                "price_display": tenant.format_amount(i.price_minor),
                "cancelled": i.cancelled_at is not None,
                "refunded_minor": i.refunded_minor,
            }
            for i in order.items.all()
        ],
        "tickets": [],
        "cancellation": _cancellation_data(order, tenant),
        "refunded": _refunded_data(order, tenant),
        "postponement": _postponement_data(order, tenant),
    }
    if with_tickets and order.status == Order.PAID:
        data["tickets"] = [
            {"id": str(t.pk), "seat_key": t.seat_key, "status": t.status, "token": t.token}
            for t in Ticket.objects.filter(order_item__order=order).order_by("seat_key")
        ]
    return data


class OrderInput(serializers.Serializer[Any]):
    """What the buyer sends at checkout."""

    hold = serializers.UUIDField()
    email = serializers.EmailField()
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    terms_accepted = serializers.BooleanField(default=False)
    marketing_consent = serializers.BooleanField(default=False)
    start_checkout = serializers.BooleanField(default=True)


def _return_url(order: Order, token: str) -> str:
    """Build the page the buyer returns to after paying.

    Args:
        order: The order being described or acted on.
        token: The order's secret access token, from the link the buyer was sent.

    Returns:
        The order page URL the payment provider sends the buyer back to.
    """
    return f"{settings.PUBLIC_BASE_URL}/site/orders/{order.pk}?token={token}"


def _checkout(order: Order, token: str) -> dict[str, Any]:
    """Create the payment session after the order is committed. Never loses the order.

    Args:
        order: The order being described or acted on.
        token: The order's secret access token, from the link the buyer was sent.

    Returns:
        A dict with the payment state and, when ready, the provider checkout URL.
    """
    if order.total_minor == 0:
        payments.finalise_free_order(order.pk)
        return {"payment": "not_required"}
    try:
        return {
            "payment": "ready",
            "checkout_url": payments.start_checkout(order.pk, _return_url(order, token)),
        }
    except payments.PaymentUnavailableError:
        return {"payment": "payment_unavailable"}


class OrderCreateView(Public):
    """Turn the guest's hold into an order and start payment, in one request."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "hold"

    @extend_schema(request=OrderInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create the order, then (after the commit) the payment session.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the order, a one-time access token and the payment state.
        """
        data = OrderInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        guest_id = access.get_guest_id(request)
        if guest_id is None:
            raise BookingError("cookies_required", "Your browser must allow cookies to book.")

        def run() -> Response:
            """Create the order, turning booking rule errors into responses.

            Returns:
                201 with the new order, or the booking error with its status.
            """
            try:
                order, token = services.create_order(
                    guest_id,
                    v["hold"],
                    v["email"],
                    v["name"],
                    v["terms_accepted"],
                    v["marketing_consent"],
                )
            except BookingError as error:
                return Response(
                    {"code": error.code, "detail": error.detail, "seat_keys": error.seat_keys},
                    status=error.status,
                )
            extra = _checkout(order, token) if v["start_checkout"] else {"payment": "not_started"}
            order = Order.objects.select_related(
                "contact", "occurrence__event", "occurrence__room__location"
            ).get(pk=order.pk)
            return Response({**order_data(order), "order_token": token, **extra}, status=201)

        return _idempotent(request, f"order:{guest_id}", run)


class OrderDetailView(Public):
    """An order and, once paid, its tickets. The page polls this after payment."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, order_id: UUID) -> Response:
        """Return the order.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            The order as the buyer sees it.
        """
        return Response(order_data(access.resolve_order(request, order_id)))


class OrderCheckoutView(Public):
    """A new payment session for an unpaid order: a retry after a failed start or payment."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "hold"

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Start another payment attempt (at most three).

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            The payment state and a new checkout URL when one could be made.
        """
        order = access.resolve_order(request, order_id)
        token = request.headers.get("X-Order-Token") or request.query_params.get("token", "")
        return Response(_checkout(order, token))


class TicketsPdfView(Public):
    """All of an order's tickets as one PDF, one page per ticket."""

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request: Request, order_id: UUID) -> HttpResponse:
        """Download the PDF. Only for paid orders.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            The tickets as a PDF download.
        """
        order = access.resolve_order(request, order_id)
        if order.status != Order.PAID:
            raise BookingError(
                "order_not_paid", "Tickets are ready once the order is paid.", status=409
            )
        response = HttpResponse(order_pdf(order), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="tickets-{order.reference}.pdf"'
        return response


class TicketQrView(Public):
    """One ticket's QR code, as an image the page can show."""

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request: Request, order_id: UUID, ticket_id: UUID) -> HttpResponse:
        """The QR image. The token is the same one shown in the PDF.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.
            ticket_id: Primary key of the ticket, taken from the URL.

        Returns:
            The ticket's QR code as an SVG image.
        """
        order = access.resolve_order(request, order_id)
        ticket = Ticket.objects.filter(pk=ticket_id, order_item__order=order).first()
        if ticket is None:
            raise BookingError("not_found", "We could not find that ticket.", status=404)
        return HttpResponse(qr_svg(ticket.token), content_type="image/svg+xml")


class ResendView(Public):
    """Send the tickets to the order's email again."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "email_link"

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Email the PDF again.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            A response saying the email was sent again.
        """
        order = access.resolve_order(request, order_id)
        if order.status != Order.PAID:
            raise BookingError(
                "order_not_paid", "Tickets are ready once the order is paid.", status=409
            )
        emails.send_confirmation(order)
        return Response({"status": "sent"})


# ---- find my tickets ---------------------------------------------------------------------------


class EmailLinkInput(serializers.Serializer[Any]):
    """The email to look up."""

    email = serializers.EmailField()


class MyTicketsEmailLinkView(Public):
    """Email a one-time link to the list of orders, and say whether the email was found."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "email_link"

    @extend_schema(request=EmailLinkInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Send the link if there are orders, and say what happened.

        The answer tells the buyer whether the email has tickets, so they are not left waiting
        for an email that will never come. The limits per email and per address still apply.

        Args:
            request: The incoming DRF request.

        Returns:
            ``status`` is ``sent``, ``not_found``, ``too_many`` or ``disabled``, with a message.
        """
        data = EmailLinkInput(data=request.data)
        data.is_valid(raise_exception=True)
        tenant = TenantSettings.load()
        address = data.validated_data["email"].strip().lower()
        if not tenant.find_my_tickets_enabled:
            return Response(
                {"status": "disabled", "detail": "Finding tickets by email is switched off."}
            )
        # A limit per email address, on top of the limit per IP address.
        counter = f"mytickets:{address}"
        count = cache.get(counter, 0)
        if count >= 3:
            return Response(
                {
                    "status": "too_many",
                    "detail": "Too many requests for this email. Please try again in an hour.",
                }
            )
        cache.set(counter, count + 1, 3600)
        contact = Contact.objects.filter(email=address).first()
        if contact is None or not contact.orders.filter(status=Order.PAID).exists():
            return Response(
                {"status": "not_found", "detail": f"We could not find any tickets for {address}."}
            )
        token = secrets.token_urlsafe(32)
        TicketListLink.objects.create(
            contact=contact,
            token_hash=hash_token(token),
            expires_at=timezone.now() + timedelta(minutes=settings.TICKET_LIST_LINK_MINUTES),
        )
        send_mail(
            subject=f"Your tickets from {tenant.tenant_name}",
            message=(
                f"Open your tickets: {settings.PUBLIC_BASE_URL}/site/my-tickets?token={token}\n\n"
                f"The link works once and expires in {settings.TICKET_LIST_LINK_MINUTES} minutes."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[address],
        )
        return Response(
            {
                "status": "sent",
                "detail": f"We found {address} and sent a link to your tickets. It works once.",
            }
        )


class MyTicketsView(Public):
    """The orders for one email, opened with an emailed link or the session it starts."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """List paid orders. A valid link works once, then a short browser session continues.

        Args:
            request: The incoming DRF request.

        Returns:
            The paid orders for the email in the link.
        """
        token = request.query_params.get("token", "")
        email: str | None = None
        new_session = False
        if token:
            now = timezone.now()
            with transaction.atomic():
                link = (
                    TicketListLink.objects.select_for_update()
                    .select_related("contact")
                    .filter(token_hash=hash_token(token), used_at__isnull=True, expires_at__gt=now)
                    .first()
                )
                if link is not None:
                    link.used_at = now
                    link.save(update_fields=["used_at", "updated_at"])
                    email = link.contact.email
                    new_session = True
        if email is None:
            email = access.list_session_email(request)
        if email is None:
            raise BookingError(
                "link_invalid", "This link has expired or was already used.", status=403
            )
        orders = (
            Order.objects.filter(contact__email=email, status=Order.PAID)
            .select_related("contact", "occurrence__event", "occurrence__room__location")
            .order_by("-paid_at")
        )
        response = Response({"orders": [order_data(o, with_tickets=False) for o in orders]})
        if new_session:
            access.set_list_cookie(response, email)
        return response


class CodeInput(serializers.Serializer[Any]):
    """The six-digit code from the email."""

    code = serializers.CharField(max_length=12)


class CancelCodeView(Public):
    """Email a code that confirms cancelling on the site."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "email_link"

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Send the code, if the buyer may cancel this order on the site.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            A response saying a code was emailed.
        """
        order = access.resolve_order(request, order_id)
        emails.send_code(
            order, OrderCode.CANCEL, flows.start_buyer_request(order, OrderCode.CANCEL)
        )
        return Response({"status": "sent"})


class CancelView(Public):
    """Cancel on the site under the rules saved with the order."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "hold"

    @extend_schema(request=CodeInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Cancel the whole order and refund the share the rules allow.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            The cancelled order's new state and the refund amount.
        """
        data = CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        order = access.resolve_order(request, order_id)
        quote = flows.buyer_cancel(order.pk, data.validated_data["code"])
        emails.notify_cancelled(order)
        return Response({"status": "cancelled", "refund_minor": quote.refund_minor})


class PostponementRefundCodeView(Public):
    """Email a code that confirms taking a postponement refund."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "email_link"

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Send the code, if a refund is on offer for this order.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            A response saying a code was emailed.
        """
        order = access.resolve_order(request, order_id)
        code = flows.start_buyer_request(order, OrderCode.POSTPONEMENT_REFUND)
        emails.send_code(order, OrderCode.POSTPONEMENT_REFUND, code)
        return Response({"status": "sent"})


class PostponementRefundView(Public):
    """Take the refund a postponement offered."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "hold"

    @extend_schema(request=CodeInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, order_id: UUID) -> Response:
        """Cancel the order and refund it by the rule of the offer, once.

        Args:
            request: The incoming DRF request.
            order_id: Primary key of the order, taken from the URL.

        Returns:
            The cancelled order's new state and the refund amount.
        """
        data = CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        order = access.resolve_order(request, order_id)
        offer = flows.buyer_postponement_refund(order.pk, data.validated_data["code"])
        emails.notify_cancelled(order)
        return Response({"status": "refunded", "refund_minor": offer["refund_minor"]})
