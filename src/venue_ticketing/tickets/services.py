"""Creating tickets."""

import uuid
from datetime import datetime

from venue_ticketing.booking.models import OrderItem
from venue_ticketing.catalog.models import Occurrence

from .models import Ticket
from .signing import sign_ticket, verify_token


def issue_ticket(item: OrderItem, occurrence: Occurrence, now: datetime) -> Ticket:
    """Create the ticket for a paid seat, with its signed token. One valid ticket per item.

    Args:
        item: The paid order item (seat) to issue for.
        occurrence: The showing the ticket is for.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The new ticket.
    """
    existing = Ticket.objects.filter(order_item=item, status=Ticket.VALID).first()
    if existing is not None:
        return existing
    ticket_id = uuid.uuid4()
    token, scheme, key_id = sign_ticket(ticket_id)
    return Ticket.objects.create(
        id=ticket_id,
        order_item=item,
        occurrence=occurrence,
        seat_key=item.seat_key,
        scheme=scheme,
        key_id=key_id,
        token=token,
    )


def void_tickets(item: OrderItem) -> int:
    """Void every valid ticket of an item. Their codes are refused from then on.

    Args:
        item: The order item whose tickets are voided.

    Returns:
        Number of tickets voided.
    """
    return Ticket.objects.filter(order_item=item, status=Ticket.VALID).update(status=Ticket.VOID)


def valid_ticket_for(token: str) -> Ticket | None:
    """The ticket a code opens, if the signature is genuine and the ticket is still valid.

    Args:
        token: The token read from a QR code.

    Returns:
        The ticket, or None.
    """
    verified = verify_token(token)
    if verified is None:
        return None
    return Ticket.objects.filter(pk=verified.ticket_id, token=token, status=Ticket.VALID).first()
