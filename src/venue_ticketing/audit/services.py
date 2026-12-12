"""Writing to the audit log."""

from typing import Any

from django.db.models import Model

from venue_ticketing.accounts.models import User

from .models import AuditEntry


def record(
    actor: User | None,
    action: str,
    summary: str,
    target: Model | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEntry:
    """Record that ``actor`` did ``action``.

    Call this inside the same database transaction as the change itself, so the log can never show
    something that was rolled back, or miss something that was kept.

    Args:
        actor: The staff user who did it, or None for the system.
        action: A dotted action name such as "order.cancelled".
        summary: One plain sentence saying what happened.
        target: The object it happened to, or None.
        details: Extra JSON-safe details.

    Returns:
        The saved audit entry.
    """
    return AuditEntry.objects.create(
        actor=actor,
        actor_email=actor.email if actor else "",
        action=action,
        target_type=target._meta.label_lower if target is not None else "",
        target_id=str(target.pk) if target is not None else "",
        summary=summary[:300],
        details=details or {},
    )
