"""The metrics endpoint that the tenant's collector reads."""

import hmac

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from venue_ticketing.events.models import OutboxEvent

from .metrics import OUTBOX_PENDING, registry


def metrics(request: HttpRequest) -> HttpResponse:
    """Return metrics. Needs ``Authorization: Bearer <METRICS_TOKEN>``; off when no token is set.

    Args:
        request: The incoming Django request.

    Returns:
        The metrics text, or an error when the token is wrong or unset.
    """
    token = settings.METRICS_TOKEN
    if not token:
        return HttpResponse(status=404)
    given = request.headers.get("Authorization", "").removeprefix("Bearer ")
    if not hmac.compare_digest(given.encode(), token.encode()):
        return HttpResponse(status=403)
    OUTBOX_PENDING.set(OutboxEvent.objects.filter(published_at__isnull=True).count())
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
