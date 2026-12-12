"""This tenant's link to the central admin: signed event batches and heartbeats.

The tenant always pushes outwards. Nothing in the tenant is opened to the central admin. If the
central admin is down, events wait in the outbox table and the tenant keeps selling.
"""

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import transaction

from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.health.checks import check_cache, check_database

from .models import OutboxEvent

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
TIMEOUT_SECONDS = 10


class CentralError(Exception):
    """The central admin could not be reached or refused the request."""


def configured() -> bool:
    """Whether this deployment is set up to report to a central admin.

    Returns:
        True when the tenant ID, the address and the shared secret are all set.
    """
    return bool(settings.TENANT_ID and settings.CENTRAL_ADMIN_URL and settings.CENTRAL_ADMIN_SECRET)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """Sign a request body with the shared secret. The timestamp is part of what is signed.

    Args:
        secret: The tenant's shared secret.
        timestamp: Unix time in seconds, as text.
        body: The raw request body.

    Returns:
        The hex signature.
    """
    message = timestamp.encode() + b"." + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _post(path: str, payload: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Send a signed JSON request to the central admin and read its answer.

    Args:
        path: The endpoint path under the central admin's address.
        payload: The JSON body.
        now: Current time, used for the signature timestamp.

    Returns:
        The decoded JSON answer.
    """
    body = json.dumps(payload, separators=(",", ":")).encode()
    stamp = str(int(now.timestamp()))
    request = urllib.request.Request(  # noqa: S310 - the address comes from settings, not users
        settings.CENTRAL_ADMIN_URL.rstrip("/") + path,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Tenant-Id": settings.TENANT_ID,
            "X-Timestamp": stamp,
            "X-Signature": sign(settings.CENTRAL_ADMIN_SECRET, stamp, body),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CentralError(str(error)) from error


# The one place the network is touched, so tests can route it into the central app.
transport = _post


def send_pending(now: datetime | None = None) -> int:
    """Send the next batch of events the central admin has not accepted yet, oldest first.

    The events are marked sent only after the central admin accepted the batch. A repeat is
    harmless because the central admin ignores event IDs it has seen.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Number of events sent.
    """
    if not configured():
        return 0
    now = now or db_now()
    with transaction.atomic():
        batch = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(sent_to_central_at__isnull=True)
            .order_by("created_at", "id")[:BATCH_SIZE]
        )
        if not batch:
            return 0
        events = [
            {
                "id": str(e.pk),
                "type": e.type,
                "payload": e.payload,
                "occurred_at": e.created_at.isoformat(),
            }
            for e in batch
        ]
        try:
            transport("/api/v1/central/ingest/events", {"events": events}, now)
        except CentralError as error:
            logger.warning("central admin did not accept events: %s", error)
            return 0
        OutboxEvent.objects.filter(pk__in=[e.pk for e in batch]).update(sent_to_central_at=now)
    return len(batch)


def send_heartbeat(now: datetime | None = None) -> bool:
    """Tell the central admin this tenant is alive, and apply the features it answers with.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        True when the central admin answered.
    """
    if not configured():
        return False
    now = now or db_now()
    payload = {
        "sent_at": now.isoformat(),
        "version": settings.PLATFORM_VERSION,
        "queue_size": OutboxEvent.objects.filter(sent_to_central_at__isnull=True).count(),
        "db_ok": check_database(),
        "cache_ok": check_cache(),
    }
    try:
        answer = transport("/api/v1/central/ingest/heartbeat", payload, now)
    except CentralError as error:
        logger.warning("central admin did not answer the heartbeat: %s", error)
        return False
    apply_features(answer.get("features"))
    return True


def apply_features(features: list[str] | None) -> None:
    """Store the features the central admin switched on, so this tenant's endpoints follow them.

    Args:
        features: The enabled feature names, or None for everything.
    """
    tenant = TenantSettings.load()
    if tenant.enabled_features != features:
        tenant.enabled_features = features
        tenant.save(update_fields=["enabled_features", "updated_at"])
