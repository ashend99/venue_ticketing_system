"""Central admin tables: tenants, received events, packages, releases and alerts."""

from django.db import models

from venue_ticketing.core.models import BaseModel


class Package(BaseModel):
    """A named set of features a tenant can be given."""

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=300, blank=True)
    # Feature names from ``core.features.ALL_FEATURES``.
    features = models.JSONField(default=list)

    def __str__(self) -> str:
        """Show the package as its name.

        Returns:
            The package name.
        """
        return self.name


class Tenant(BaseModel):
    """One tenant deployment the central admin watches."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    STATUSES = [(ACTIVE, "Active"), (SUSPENDED, "Suspended")]

    slug = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=200)
    domain = models.CharField(max_length=200, blank=True)
    region = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE)
    package = models.ForeignKey(Package, null=True, blank=True, on_delete=models.SET_NULL)
    # Features switched on or off for this tenant on top of its package: {"scanning": false}.
    feature_overrides = models.JSONField(default=dict, blank=True)
    # The shared secret that signs this tenant's batches, stored encrypted.
    secret_encrypted = models.TextField()
    # The order tenants receive a release in. Lower goes first.
    rollout_position = models.PositiveIntegerField(default=0)

    # What the last heartbeat said.
    version = models.CharField(max_length=40, blank=True)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    queue_size = models.PositiveIntegerField(default=0)
    db_ok = models.BooleanField(default=True)
    cache_ok = models.BooleanField(default=True)
    # The alert state last recorded: waiting, healthy, degraded, late or silent.
    alert_state = models.CharField(max_length=10, default="waiting")

    # Product figures, built by applying events once each.
    orders_paid = models.PositiveIntegerField(default=0)
    orders_cancelled = models.PositiveIntegerField(default=0)
    orders_refunded = models.PositiveIntegerField(default=0)
    revenue_minor = models.BigIntegerField(default=0)
    tickets_scanned = models.PositiveIntegerField(default=0)
    occurrences_published = models.PositiveIntegerField(default=0)
    last_event_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["rollout_position", "created_at"]

    def __str__(self) -> str:
        """Show the tenant as its name.

        Returns:
            The tenant name.
        """
        return self.name


class TenantEvent(BaseModel):
    """An event a tenant sent. The pair tenant + event id is unique, so a repeat is ignored."""

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="events")
    event_id = models.UUIDField()
    type = models.CharField(max_length=100, db_index=True)
    payload = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField()

    class Meta:
        ordering = ["-occurred_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "event_id"], name="one_row_per_tenant_event")
        ]


class AlertLog(BaseModel):
    """A change of a tenant's alert state, so the history is kept."""

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="alerts")
    state = models.CharField(max_length=10)
    previous_state = models.CharField(max_length=10)

    class Meta:
        ordering = ["-created_at"]


class Release(BaseModel):
    """A platform version that can be rolled out to tenants."""

    version = models.CharField(max_length=40, unique=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]


class Rollout(BaseModel):
    """The state of one release on one tenant."""

    PENDING = "pending"
    APPROVED = "approved"
    DEPLOYED = "deployed"
    STATUSES = [(PENDING, "Pending"), (APPROVED, "Approved"), (DEPLOYED, "Deployed")]

    release = models.ForeignKey(Release, on_delete=models.CASCADE, related_name="rollouts")
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="rollouts")
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["release", "tenant"], name="one_rollout_per_tenant")
        ]
