"""Short emailed codes that confirm a buyer's own cancellation or refund request."""

import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction

from venue_ticketing.catalog.services import db_now

from .models import Order, OrderCode
from .services import BookingError, hash_token

OK = "ok"
INVALID = "invalid"
EXPIRED = "expired"


def _hash(order: Order, purpose: str, code: str) -> str:
    # The order and purpose are mixed in, so a code for one request cannot confirm another.
    """Hash a code together with its order and purpose.

    Args:
        order: The order the code belongs to.
        purpose: What the code is for.
        code: The plain code.

    Returns:
        The hash that is stored instead of the code.
    """
    return hash_token(f"{order.pk}:{purpose}:{code}")


@transaction.atomic
def issue_code(order: Order, purpose: str, now: datetime | None = None) -> str:
    """Make a new six-digit code for an order. Earlier unused codes stop working.

    Args:
        order: The order concerned.
        purpose: What the code is for: cancel or postponement_refund.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The new plain code, to be emailed (only its hash is stored).
    """
    now = now or db_now()
    OrderCode.objects.filter(order=order, purpose=purpose, used_at__isnull=True).update(used_at=now)
    code = f"{secrets.randbelow(10**6):06d}"
    OrderCode.objects.create(
        order=order,
        purpose=purpose,
        code_hash=_hash(order, purpose, code),
        expires_at=now + timedelta(minutes=settings.ORDER_CODE_MINUTES),
    )
    return code


@transaction.atomic
def _check(order: Order, purpose: str, code: str, now: datetime) -> str:
    """Compare a code. A right code is used up; a wrong one counts as a try.

    Args:
        order: The order concerned.
        purpose: What the code is for: cancel or postponement_refund.
        code: The code the buyer typed, or the new code to hash.
        now: The current time; passed in by tests, otherwise read from the database clock.

    Returns:
        OK, EXPIRED or INVALID.
    """
    row = (
        OrderCode.objects.select_for_update()
        .filter(order=order, purpose=purpose, used_at__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if row is None or row.attempts >= settings.ORDER_CODE_MAX_TRIES:
        return INVALID
    if row.expires_at <= now:
        return EXPIRED
    if row.code_hash != _hash(order, purpose, code.strip()):
        row.attempts += 1
        row.save(update_fields=["attempts", "updated_at"])
        return INVALID
    row.used_at = now
    row.save(update_fields=["used_at", "updated_at"])
    return OK


def use_code(order: Order, purpose: str, code: str, now: datetime | None = None) -> None:
    """Accept a right code (once) or raise. Call outside any larger transaction.

    The result is saved before this returns, so wrong tries are counted even though the caller then
    raises.

    Args:
        order: The order concerned.
        purpose: What the code is for: cancel or postponement_refund.
        code: The code the buyer typed, or the new code to hash.
        now: The current time; passed in by tests, otherwise read from the database clock.
    """
    outcome = _check(order, purpose, code, now or db_now())
    if outcome == EXPIRED:
        raise BookingError("code_expired", "That code has run out. Ask for a new one.", status=409)
    if outcome != OK:
        raise BookingError("code_invalid", "That code is not right.", status=400)
