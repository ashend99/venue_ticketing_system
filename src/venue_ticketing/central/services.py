"""Central admin rules: receiving tenant events, health, features and releases."""

import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F

from venue_ticketing.audit.services import record
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.features import ALL_FEATURES
from venue_ticketing.events.central_link import sign

from .models import AlertLog, Package, Release, Rollout, Tenant, TenantEvent

# Alert states, worst last. "waiting" means no heartbeat has ever arrived.
WAITING, HEALTHY, DEGRADED, LATE, SILENT = "waiting", "healthy", "degraded", "late", "silent"
LATE_AFTER = timedelta(minutes=3)
SILENT_AFTER = timedelta(minutes=10)
QUEUE_LIMIT = 1000


class CentralError(Exception):
    """A request the central admin refuses, with a message fit to show to staff."""


def _fernet() -> Fernet:
    """Build the cipher that protects tenant secrets at rest.

    Returns:
        A Fernet cipher using the deployment's encryption key.
    """
    return Fernet(settings.TOTP_ENCRYPTION_KEY.encode())


def tenant_secret(tenant: Tenant) -> str:
    """Decrypt a tenant's shared secret.

    Args:
        tenant: The tenant.

    Returns:
        The secret in clear text.
    """
    return _fernet().decrypt(tenant.secret_encrypted.encode()).decode()


def create_tenant(
    name: str,
    slug: str,
    domain: str = "",
    region: str = "",
    package: Package | None = None,
    user: Any = None,
) -> tuple[Tenant, str]:
    """Register a tenant and make its shared secret.

    The secret is returned once, to be placed in the new deployment's settings. Only an encrypted
    copy is kept.

    Args:
        name: The tenant's display name.
        slug: Short unique ID, which the deployment uses as its TENANT_ID.
        domain: The tenant's domain.
        region: Where it is deployed.
        package: The package it starts with.
        user: The staff member doing it, for the audit log.

    Returns:
        The tenant and its secret.
    """
    if Tenant.objects.filter(slug=slug).exists():
        raise CentralError("A tenant with this ID already exists.")
    secret = secrets.token_urlsafe(32)
    last = Tenant.objects.order_by("-rollout_position").first()
    tenant = Tenant.objects.create(
        slug=slug,
        name=name,
        domain=domain,
        region=region,
        package=package,
        secret_encrypted=_fernet().encrypt(secret.encode()).decode(),
        rollout_position=(last.rollout_position + 1) if last else 0,
    )
    record(user, "tenant.created", f"Registered tenant {name}", tenant)
    return tenant, secret


def verify_request(
    tenant_id: str, timestamp: str, signature: str, body: bytes, now: datetime | None = None
) -> Tenant:
    """Check that a request really comes from the named tenant and is fresh.

    Args:
        tenant_id: The tenant slug from the request header.
        timestamp: The signed Unix time from the request header.
        signature: The signature from the request header.
        body: The raw request body.
        now: Current time; passed in by tests.

    Returns:
        The tenant that sent it.
    """
    now = now or db_now()
    tenant = Tenant.objects.filter(slug=tenant_id).first()
    # One message for every failure, so a caller cannot tell which part was wrong.
    refusal = CentralError("The request could not be verified.")
    if tenant is None or tenant.status != Tenant.ACTIVE:
        raise refusal
    try:
        age = abs(now.timestamp() - int(timestamp))
    except ValueError as error:
        raise refusal from error
    if age > settings.CENTRAL_SIGNATURE_MAX_AGE_SECONDS:
        raise refusal
    expected = sign(tenant_secret(tenant), timestamp, body)
    if not secrets.compare_digest(expected, signature):
        raise refusal
    return tenant


def _apply(tenant: Tenant, event_type: str, payload: dict[str, Any]) -> None:
    """Change the tenant's figures for one event.

    Args:
        tenant: The tenant the event belongs to.
        event_type: The event type name.
        payload: The event details.
    """
    if event_type == "order.paid":
        Tenant.objects.filter(pk=tenant.pk).update(
            orders_paid=F("orders_paid") + 1,
            revenue_minor=F("revenue_minor") + int(payload.get("total_minor", 0)),
        )
    elif event_type == "order.cancelled":
        Tenant.objects.filter(pk=tenant.pk).update(orders_cancelled=F("orders_cancelled") + 1)
    elif event_type == "order.refunded":
        Tenant.objects.filter(pk=tenant.pk).update(orders_refunded=F("orders_refunded") + 1)
    elif event_type == "ticket.scanned":
        Tenant.objects.filter(pk=tenant.pk).update(tickets_scanned=F("tickets_scanned") + 1)
    elif event_type == "occurrence.published":
        Tenant.objects.filter(pk=tenant.pk).update(
            occurrences_published=F("occurrences_published") + 1
        )


def ingest_events(tenant: Tenant, events: list[dict[str, Any]]) -> int:
    """Store a batch of events and apply each new one once, oldest first.

    An event ID seen before is skipped, so a batch sent twice changes nothing the second time.

    Args:
        tenant: The tenant that sent the batch.
        events: The events: each has id, type, payload and occurred_at.

    Returns:
        Number of new events applied.
    """
    applied = 0
    for item in sorted(events, key=lambda e: str(e["occurred_at"])):
        try:
            # A savepoint per event: a repeat fails alone and the rest of the batch goes on.
            with transaction.atomic():
                TenantEvent.objects.create(
                    tenant=tenant,
                    event_id=UUID(str(item["id"])),
                    type=str(item["type"])[:100],
                    payload=item.get("payload") or {},
                    occurred_at=item["occurred_at"],
                )
                _apply(tenant, str(item["type"]), item.get("payload") or {})
        except IntegrityError:
            continue
        applied += 1
    if applied:
        Tenant.objects.filter(pk=tenant.pk).update(last_event_at=db_now())
    return applied


def effective_features(tenant: Tenant) -> list[str]:
    """Work out which features a tenant has: its package, then its own switches.

    Args:
        tenant: The tenant.

    Returns:
        The enabled feature names. A tenant with no package has everything.
    """
    base = set(tenant.package.features) if tenant.package else set(ALL_FEATURES)
    for name, on in tenant.feature_overrides.items():
        if on:
            base.add(name)
        else:
            base.discard(name)
    return [name for name in ALL_FEATURES if name in base]


def ingest_heartbeat(
    tenant: Tenant, data: dict[str, Any], now: datetime | None = None
) -> list[str]:
    """Record a heartbeat, note a finished rollout, and answer with the tenant's features.

    Args:
        tenant: The tenant that sent it.
        data: The heartbeat: version, queue_size, db_ok and cache_ok.
        now: Current time; passed in by tests.

    Returns:
        The features the tenant should have.
    """
    now = now or db_now()
    tenant.version = str(data.get("version", ""))[:40]
    tenant.queue_size = max(0, int(data.get("queue_size", 0)))
    tenant.db_ok = bool(data.get("db_ok", True))
    tenant.cache_ok = bool(data.get("cache_ok", True))
    tenant.last_heartbeat_at = now
    tenant.save(
        update_fields=[
            "version",
            "queue_size",
            "db_ok",
            "cache_ok",
            "last_heartbeat_at",
            "updated_at",
        ]
    )
    # A tenant running the release's version has finished that rollout.
    Rollout.objects.filter(
        tenant=tenant,
        release__version=tenant.version,
        status__in=[Rollout.PENDING, Rollout.APPROVED],
    ).update(status=Rollout.DEPLOYED)
    refresh_alert(tenant, now)
    return effective_features(tenant)


def health_state(tenant: Tenant, now: datetime | None = None) -> str:
    """Work out a tenant's alert state from its last heartbeat.

    Args:
        tenant: The tenant.
        now: Current time; passed in by tests.

    Returns:
        waiting (never heard), silent, late, degraded (heard but unwell) or healthy.
    """
    now = now or db_now()
    if tenant.last_heartbeat_at is None:
        return WAITING
    age = now - tenant.last_heartbeat_at
    if age >= SILENT_AFTER:
        return SILENT
    if age >= LATE_AFTER:
        return LATE
    if not tenant.db_ok or not tenant.cache_ok or tenant.queue_size > QUEUE_LIMIT:
        return DEGRADED
    return HEALTHY


def refresh_alert(tenant: Tenant, now: datetime | None = None) -> str:
    """Store the tenant's alert state, and log it when it changed.

    Args:
        tenant: The tenant.
        now: Current time; passed in by tests.

    Returns:
        The current state.
    """
    state = health_state(tenant, now)
    if state != tenant.alert_state:
        AlertLog.objects.create(tenant=tenant, state=state, previous_state=tenant.alert_state)
        tenant.alert_state = state
        tenant.save(update_fields=["alert_state", "updated_at"])
    return state


def check_tenants(now: datetime | None = None) -> int:
    """Re-check every active tenant, so a tenant that went quiet is marked late then silent.

    Args:
        now: Current time; passed in by tests.

    Returns:
        Number of tenants whose state changed.
    """
    changed = 0
    for tenant in Tenant.objects.filter(status=Tenant.ACTIVE):
        before = tenant.alert_state
        if refresh_alert(tenant, now) != before:
            changed += 1
    return changed


def set_feature(tenant: Tenant, feature: str, enabled: bool, user: Any = None) -> Tenant:
    """Switch one feature on or off for a tenant. It reaches the tenant on its next heartbeat.

    Args:
        tenant: The tenant.
        feature: A feature name.
        enabled: True to turn it on.
        user: The staff member doing it.

    Returns:
        The updated tenant.
    """
    if feature not in ALL_FEATURES:
        raise CentralError("Unknown feature.")
    tenant.feature_overrides = {**tenant.feature_overrides, feature: enabled}
    tenant.save(update_fields=["feature_overrides", "updated_at"])
    state = "on" if enabled else "off"
    record(user, "tenant.feature", f"Switched {feature} {state} for {tenant.name}", tenant)
    return tenant


def create_release(version: str, notes: str = "", user: Any = None) -> Release:
    """Add a platform version and a pending rollout for every active tenant.

    Args:
        version: The version label, such as 1.4.0.
        notes: What changed.
        user: The staff member doing it.

    Returns:
        The release.
    """
    if Release.objects.filter(version=version).exists():
        raise CentralError("This version already exists.")
    with transaction.atomic():
        release = Release.objects.create(version=version, notes=notes)
        Rollout.objects.bulk_create(
            Rollout(release=release, tenant=t, status=Rollout.PENDING)
            for t in Tenant.objects.filter(status=Tenant.ACTIVE)
        )
    record(user, "release.created", f"Added release {version}", release)
    return release


def approve_rollout(rollout: Rollout, user: Any = None) -> Rollout:
    """Approve a release for one tenant, once every tenant before it is deployed and healthy.

    That order also means only one tenant is being updated at a time.

    Args:
        rollout: The tenant's rollout to approve.
        user: The staff member approving it.

    Returns:
        The updated rollout.
    """
    if rollout.status != Rollout.PENDING:
        raise CentralError("This rollout was already approved.")
    earlier = Rollout.objects.filter(
        release=rollout.release, tenant__rollout_position__lt=rollout.tenant.rollout_position
    ).exclude(status=Rollout.DEPLOYED)
    if earlier.exists():
        raise CentralError("An earlier tenant has not finished this release yet.")
    unwell = Tenant.objects.filter(
        status=Tenant.ACTIVE, rollout_position__lt=rollout.tenant.rollout_position
    ).exclude(alert_state=HEALTHY)
    if unwell.exists():
        raise CentralError("An earlier tenant is not healthy yet.")
    rollout.status = Rollout.APPROVED
    rollout.save(update_fields=["status", "updated_at"])
    record(
        user,
        "rollout.approved",
        f"Approved {rollout.release.version} for {rollout.tenant.name}",
        rollout,
    )
    return rollout
