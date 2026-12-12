"""Creating tickets."""

import uuid
from datetime import datetime

from venue_ticketing.booking.models import OrderItem
from venue_ticketing.catalog.models import Occurrence

from .models import Ticket
from .signing import sign_ticket


def issue_ticket(item: OrderItem, occurrence: Occurrence, now: datetime) -> Ticket:
    """Create the ticket for a paid seat, with its signed token. One ticket per order item."""
    existing = Ticket.objects.filter(order_item=item).first()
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
