"""Builders shared by booking tests.

Occurrences here are on sale at the real current time, because the API reads the database clock.
Service-level tests move time forward by passing ``now`` explicitly.
"""

import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

from rest_framework.test import APIClient

from tests.catalog.helpers import make_event, make_layout, make_occurrence
from venue_ticketing.booking import services
from venue_ticketing.booking.models import Hold, Order
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import Occurrence


def on_sale_occurrence(price_front: int = 5000, price_back: int = 3000) -> Occurrence:
    """A published occurrence whose sales opened yesterday, starting in ten days."""
    now = datetime.now(UTC)
    event = make_event(
        make_layout(name=uuid.uuid4().hex[:8]), price_front=price_front, price_back=price_back
    )
    occurrence = make_occurrence(
        event, start=now + timedelta(days=10), public_sales_open_at=now - timedelta(days=1)
    )
    return catalog.publish_occurrence(occurrence, now=now)


def guest(n: int = 1) -> UUID:
    """A stable guest ID."""
    return uuid.UUID(int=n)


def hold_seats(occurrence: Occurrence, keys: list[str], who: int = 1) -> Hold:
    """Hold seats for a guest."""
    return services.create_hold(guest(who), occurrence.pk, keys)


def pending_order(
    keys: list[str] | None = None, who: int = 1, occurrence: Occurrence | None = None
) -> tuple[Order, str]:
    """A pending order for the given seats, and its order link token."""
    occurrence = occurrence or on_sale_occurrence()
    hold = hold_seats(occurrence, keys or ["A1", "A2"], who)
    return services.create_order(guest(who), hold.pk, "Buyer@Example.com", "Bo", True)


def api() -> APIClient:
    """A fresh client with no cookies."""
    return APIClient()


def paid_order(
    keys: list[str] | None = None, who: int = 1, occurrence: Occurrence | None = None
) -> tuple[Order, str]:
    """A paid order with tickets, and its order link token."""
    order, token = pending_order(keys, who, occurrence)
    services.finalise_paid_order(order.pk)
    order.refresh_from_db()
    return order, token
