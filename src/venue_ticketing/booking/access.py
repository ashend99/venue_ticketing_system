"""Who may see or change what: the guest cookie, order links and ticket-list sessions.

Buyers have no accounts. A signed cookie names the browser; a long random token (stored only as
a hash) opens one order; a one-time emailed link opens the list of orders for one email.
"""

import hmac
import uuid
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.core import signing
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.request import Request

from venue_ticketing.catalog.models import Occurrence, Postponement

from .models import Order
from .services import BookingError, emailed_link_token, hash_token

GUEST_SALT = "vt.guest"
LIST_SALT = "vt.list"


def get_guest_id(request: Request) -> UUID | None:
    """The guest ID from the signed cookie, or None if missing or tampered with.

    Args:
        request: The incoming DRF request.

    Returns:
        The guest's ID, or None.
    """
    raw = request.COOKIES.get(settings.GUEST_COOKIE_NAME)
    if not raw:
        return None
    try:
        value = signing.loads(raw, salt=GUEST_SALT, max_age=settings.GUEST_COOKIE_DAYS * 86400)
        return UUID(value)
    except (signing.BadSignature, ValueError):
        return None


def ensure_guest(request: Request) -> tuple[UUID, bool]:
    """The guest ID, and whether it is new (so the caller sets the cookie).

    Args:
        request: The incoming DRF request.

    Returns:
        The guest ID and True when it was just created.
    """
    existing = get_guest_id(request)
    return (existing, False) if existing else (uuid.uuid4(), True)


def set_guest_cookie(response: HttpResponse, guest_id: UUID) -> None:
    """Set the signed guest cookie: HTTP-only, HTTPS-only outside development, SameSite Lax.

    Args:
        response: The response to attach the cookie to.
        guest_id: ID from the buyer's anonymous guest cookie.
    """
    response.set_cookie(
        settings.GUEST_COOKIE_NAME,
        signing.dumps(str(guest_id), salt=GUEST_SALT),
        max_age=settings.GUEST_COOKIE_DAYS * 86400,
        httponly=True,
        secure=not settings.DEBUG,
        samesite="Lax",
    )


def set_list_cookie(response: HttpResponse, email: str) -> None:
    """After a ticket-list link is used, a short browser session opens the buyer's orders.

    Args:
        response: The response to attach the cookie to.
        email: The email whose orders the short session may list.
    """
    response.set_cookie(
        settings.LIST_COOKIE_NAME,
        signing.dumps(email, salt=LIST_SALT),
        max_age=settings.LIST_SESSION_MINUTES * 60,
        httponly=True,
        secure=not settings.DEBUG,
        samesite="Lax",
    )


def list_session_email(request: Request) -> str | None:
    """The email of the current ticket-list session, if any.

    Args:
        request: The incoming DRF request.

    Returns:
        The email, or None.
    """
    raw = request.COOKIES.get(settings.LIST_COOKIE_NAME)
    if not raw:
        return None
    try:
        return str(signing.loads(raw, salt=LIST_SALT, max_age=settings.LIST_SESSION_MINUTES * 60))
    except signing.BadSignature:
        return None


def _token_from(request: Request) -> str:
    """Read the order token the caller sent.

    Args:
        request: The incoming DRF request.

    Returns:
        The token from the header or query string, or an empty string.
    """
    return request.headers.get("X-Order-Token") or request.query_params.get("token", "")


def _link_still_open(order: Order) -> bool:
    """Say whether an order link is still within its lifetime.

    A link works until a while after the occurrence. A showing postponed with no new date keeps
    its links, because the date on record is no longer when it will happen.

    Args:
        order: The order the link opens.

    Returns:
        True while the link may be used.
    """
    limit = order.occurrence.ends_at + timedelta(days=settings.ORDER_LINK_DAYS_AFTER_EVENT)
    if timezone.now() <= limit:
        return True
    return (
        order.occurrence.status == Occurrence.POSTPONED
        and Postponement.objects.filter(
            occurrence=order.occurrence, new_starts_at__isnull=True
        ).exists()
    )


def resolve_order(request: Request, order_id: UUID) -> Order:
    """Find an order the caller may use, or raise. Unknown and forbidden look the same.

    Args:
        request: The incoming DRF request.
        order_id: Primary key of the order from the URL.

    Returns:
        The order the caller may use.
    """
    order = (
        Order.objects.select_related("contact", "occurrence__event", "occurrence__room__location")
        .filter(pk=order_id)
        .first()
    )
    denied = BookingError("order_not_found", "We could not find that order.", status=404)
    if order is None:
        raise denied
    guest = get_guest_id(request)
    if guest is not None and order.guest_id == guest:
        return order
    email = list_session_email(request)
    if email is not None and order.contact is not None and email == order.contact.email:
        return order
    token = _token_from(request)
    # Two secrets open an order: the one given at checkout and the one our emails carry.
    if (
        token
        and (
            hmac.compare_digest(hash_token(token), order.link_token_hash)
            or hmac.compare_digest(token.encode(), emailed_link_token(order).encode())
        )
        and _link_still_open(order)
    ):
        return order
    raise denied
