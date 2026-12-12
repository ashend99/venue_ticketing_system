"""Emitting and delivering outbox events."""

import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from venue_ticketing.observability.metrics import EVENTS_FAILED, EVENTS_PUBLISHED

from .models import OutboxEvent

logger = logging.getLogger(__name__)

Handler = Callable[[OutboxEvent], None]
_handlers: dict[str, list[Handler]] = defaultdict(list)

MAX_ATTEMPTS = 10
BATCH_SIZE = 100


def subscribe(event_type: str, handler: Handler) -> None:
    """Register a function to run for every event of this type."""
    _handlers[event_type].append(handler)


def clear_handlers() -> None:
    """Remove all handlers. For tests."""
    _handlers.clear()


def emit(event_type: str, payload: dict[str, Any] | None = None) -> OutboxEvent:
    """Save an event. Call it inside the transaction of the change that caused it."""
    return OutboxEvent.objects.create(type=event_type, payload=payload or {})


def publish_pending(now: datetime | None = None) -> int:
    """Deliver events that are waiting. Returns how many were delivered.

    Each event is handled on its own, so one failing handler never blocks the others. A failed
    event stays waiting and is retried the next time, up to ``MAX_ATTEMPTS`` times.
    """
    now = now or timezone.now()
    delivered = 0
    with transaction.atomic():
        # skip_locked lets several workers run at once without delivering the same event twice.
        batch = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(published_at__isnull=True, attempts__lt=MAX_ATTEMPTS)
            .order_by("created_at")[:BATCH_SIZE]
        )
        for event in batch:
            event.attempts += 1
            try:
                for handler in _handlers.get(event.type, []):
                    handler(event)
            except Exception as error:
                event.last_error = f"{type(error).__name__}: {error}"[:300]
                EVENTS_FAILED.labels(event.type).inc()
                # Only the type is logged, never the payload, which may hold personal details.
                logger.warning("outbox event failed", extra={"event_type": event.type})
            else:
                event.published_at = now
                event.last_error = ""
                EVENTS_PUBLISHED.labels(event.type).inc()
                delivered += 1
            event.save(update_fields=["attempts", "published_at", "last_error", "updated_at"])
    return delivered
