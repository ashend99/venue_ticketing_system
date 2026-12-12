"""Central admin endpoints: what tenants send in, and what central staff see and change."""

import hmac
import json
from typing import Any
from uuid import UUID

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.permissions import has_action
from venue_ticketing.core.features import ALL_FEATURES

from . import services
from .models import AlertLog, Package, Release, Rollout, Tenant, TenantEvent
from .services import CentralError


class CentralOnly(BasePermission):
    """Turns every central endpoint off in a deployment that is not the central admin."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        """Say whether this deployment is the central admin.

        Args:
            request: The incoming DRF request.
            view: The view being accessed.

        Returns:
            True when CENTRAL_ADMIN_ENABLED is set.
        """
        if not settings.CENTRAL_ADMIN_ENABLED:
            raise Http404
        return True


def _refuse(error: CentralError) -> serializers.ValidationError:
    """Turn a central rule error into a 400 answer.

    Args:
        error: The error raised by a service.

    Returns:
        The validation error to raise.
    """
    return serializers.ValidationError(str(error))


# ---------------------------------------------------------------------------
# What tenants send in. No sessions: the signature proves who sent it.
# ---------------------------------------------------------------------------


class SignedIngestView(APIView):
    """Base for the endpoints tenants call. Verifies the signature before anything else."""

    authentication_classes: list[Any] = []
    permission_classes = [CentralOnly]

    def verified(self, request: Request) -> tuple[Tenant, dict[str, Any]]:
        """Check the signature and decode the body.

        Args:
            request: The incoming DRF request.

        Returns:
            The sending tenant and the decoded JSON body.
        """
        body = request.body
        try:
            tenant = services.verify_request(
                request.headers.get("X-Tenant-Id", ""),
                request.headers.get("X-Timestamp", ""),
                request.headers.get("X-Signature", ""),
                body,
            )
            data = json.loads(body or b"{}")
        except (CentralError, ValueError) as error:
            raise serializers.ValidationError("The request could not be verified.") from error
        return tenant, data


class IngestEventsView(SignedIngestView):
    """Receive a signed batch of events."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Apply the new events in the batch once each.

        Args:
            request: The incoming DRF request.

        Returns:
            How many events were new.
        """
        tenant, data = self.verified(request)
        try:
            applied = services.ingest_events(tenant, list(data.get("events", [])))
        except (KeyError, ValueError, TypeError) as error:
            raise serializers.ValidationError(
                "The events are not in the expected shape."
            ) from error
        return Response({"applied": applied})


class IngestHeartbeatView(SignedIngestView):
    """Receive a heartbeat."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Record the heartbeat and answer with the tenant's features.

        Args:
            request: The incoming DRF request.

        Returns:
            The enabled features.
        """
        tenant, data = self.verified(request)
        return Response({"features": services.ingest_heartbeat(tenant, data)})


# ---------------------------------------------------------------------------
# What central staff see and change.
# ---------------------------------------------------------------------------


def tenant_data(tenant: Tenant) -> dict[str, Any]:
    """Describe a tenant for the screens.

    Args:
        tenant: The tenant.

    Returns:
        A JSON-safe dict.
    """
    return {
        "id": str(tenant.pk),
        "slug": tenant.slug,
        "name": tenant.name,
        "domain": tenant.domain,
        "region": tenant.region,
        "status": tenant.status,
        "package": tenant.package.name if tenant.package else None,
        "package_id": str(tenant.package_id) if tenant.package_id else None,
        "features": services.effective_features(tenant),
        "version": tenant.version,
        "state": services.health_state(tenant),
        "last_heartbeat_at": tenant.last_heartbeat_at,
        "queue_size": tenant.queue_size,
        "orders_paid": tenant.orders_paid,
        "orders_cancelled": tenant.orders_cancelled,
        "orders_refunded": tenant.orders_refunded,
        "revenue_minor": tenant.revenue_minor,
        "tickets_scanned": tenant.tickets_scanned,
        "occurrences_published": tenant.occurrences_published,
    }


class TenantInput(serializers.Serializer[Any]):
    """The details of a new tenant."""

    name = serializers.CharField(max_length=200)
    slug = serializers.SlugField(max_length=60)
    domain = serializers.CharField(max_length=200, required=False, allow_blank=True)
    region = serializers.CharField(max_length=60, required=False, allow_blank=True)
    package_id = serializers.UUIDField(required=False, allow_null=True)


class TenantListView(APIView):
    """List tenants, or register one."""

    permission_classes = [CentralOnly, has_action("central.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """All tenants with their live health.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of tenants.
        """
        return Response([tenant_data(t) for t in Tenant.objects.select_related("package")])

    @extend_schema(request=TenantInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Register a tenant. The shared secret is shown this once.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the tenant and its secret.
        """
        if not has_action("central.manage")().has_permission(request, self):
            self.permission_denied(request)
        data = TenantInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        package = (
            Package.objects.filter(pk=v.get("package_id")).first() if v.get("package_id") else None
        )
        try:
            tenant, secret = services.create_tenant(
                v["name"],
                v["slug"],
                v.get("domain", ""),
                v.get("region", ""),
                package,
                request.user,
            )
        except CentralError as error:
            raise _refuse(error) from error
        return Response({**tenant_data(tenant), "secret": secret}, status=201)


class TenantChangeInput(serializers.Serializer[Any]):
    """Changes to an existing tenant. Send only what changes."""

    package_id = serializers.UUIDField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=[Tenant.ACTIVE, Tenant.SUSPENDED], required=False)
    feature = serializers.CharField(max_length=40, required=False)
    enabled = serializers.BooleanField(required=False)


class TenantDetailView(APIView):
    """Change a tenant: its package, its status, or one feature switch."""

    permission_classes = [CentralOnly, has_action("central.manage")]

    @extend_schema(request=TenantChangeInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, tenant_id: UUID) -> Response:
        """Apply the changes sent.

        Args:
            request: The incoming DRF request.
            tenant_id: Primary key of the tenant, taken from the URL.

        Returns:
            The updated tenant.
        """
        tenant = Tenant.objects.filter(pk=tenant_id).first()
        if tenant is None:
            raise Http404
        data = TenantChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if "package_id" in v:
            package = (
                Package.objects.filter(pk=v["package_id"]).first() if v["package_id"] else None
            )
            if v["package_id"] and package is None:
                raise serializers.ValidationError({"package_id": "Unknown package."})
            tenant.package = package
        if "status" in v:
            tenant.status = v["status"]
        tenant.save(update_fields=["package", "status", "updated_at"])
        if "feature" in v:
            try:
                enabled = bool(v.get("enabled", True))
                services.set_feature(tenant, v["feature"], enabled, request.user)
            except CentralError as error:
                raise _refuse(error) from error
        return Response(tenant_data(tenant))


class PackageInput(serializers.Serializer[Any]):
    """A package: a name and the features it includes."""

    name = serializers.CharField(max_length=100)
    description = serializers.CharField(max_length=300, required=False, allow_blank=True)
    features = serializers.ListField(child=serializers.CharField(max_length=40))

    def validate_features(self, value: list[str]) -> list[str]:
        """Accept only features that exist.

        Args:
            value: The feature names sent.

        Returns:
            The names, once each.
        """
        unknown = [name for name in value if name not in ALL_FEATURES]
        if unknown:
            raise serializers.ValidationError(f"Unknown feature: {unknown[0]}.")
        return list(dict.fromkeys(value))


def package_data(package: Package) -> dict[str, Any]:
    """Describe a package for the screens.

    Args:
        package: The package.

    Returns:
        A JSON-safe dict.
    """
    return {
        "id": str(package.pk),
        "name": package.name,
        "description": package.description,
        "features": package.features,
    }


class PackageListView(APIView):
    """List packages, or add one."""

    permission_classes = [CentralOnly, has_action("central.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """All packages, and the feature names that exist.

        Args:
            request: The incoming DRF request.

        Returns:
            The packages and the available features.
        """
        return Response(
            {
                "packages": [package_data(p) for p in Package.objects.order_by("name")],
                "features": list(ALL_FEATURES),
            }
        )

    @extend_schema(request=PackageInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Add a package.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the package.
        """
        if not has_action("central.manage")().has_permission(request, self):
            self.permission_denied(request)
        data = PackageInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if Package.objects.filter(name=v["name"]).exists():
            raise serializers.ValidationError({"name": "A package with this name exists."})
        package = Package.objects.create(
            name=v["name"], description=v.get("description", ""), features=list(v["features"])
        )
        return Response(package_data(package), status=201)


class PackageDetailView(APIView):
    """Change a package's features. Tenants on it get the change on their next heartbeat."""

    permission_classes = [CentralOnly, has_action("central.manage")]

    @extend_schema(request=PackageInput, responses=OpenApiTypes.OBJECT)
    def put(self, request: Request, package_id: UUID) -> Response:
        """Replace the package's details.

        Args:
            request: The incoming DRF request.
            package_id: Primary key of the package, taken from the URL.

        Returns:
            The updated package.
        """
        package = Package.objects.filter(pk=package_id).first()
        if package is None:
            raise Http404
        data = PackageInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if Package.objects.filter(name=v["name"]).exclude(pk=package.pk).exists():
            raise serializers.ValidationError({"name": "A package with this name exists."})
        package.name = v["name"]
        package.description = v.get("description", "")
        package.features = list(v["features"])
        package.save()
        return Response(package_data(package))


class CentralReleaseInput(serializers.Serializer[Any]):
    """A new release."""

    version = serializers.CharField(max_length=40)
    notes = serializers.CharField(required=False, allow_blank=True)


def release_data(release: Release) -> dict[str, Any]:
    """Describe a release and where it stands on each tenant.

    Args:
        release: The release.

    Returns:
        A JSON-safe dict.
    """
    rollouts = release.rollouts.select_related("tenant").order_by("tenant__rollout_position")
    return {
        "id": str(release.pk),
        "version": release.version,
        "notes": release.notes,
        "created_at": release.created_at,
        "rollouts": [
            {
                "id": str(r.pk),
                "tenant": r.tenant.name,
                "status": r.status,
                "tenant_version": r.tenant.version,
            }
            for r in rollouts
        ],
    }


class ReleaseListView(APIView):
    """List releases, or add one."""

    permission_classes = [CentralOnly, has_action("central.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """All releases, newest first, with their rollouts.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of releases.
        """
        return Response([release_data(r) for r in Release.objects.all()])

    @extend_schema(request=CentralReleaseInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Add a release.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the release.
        """
        if not has_action("central.manage")().has_permission(request, self):
            self.permission_denied(request)
        data = CentralReleaseInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        try:
            release = services.create_release(v["version"], v.get("notes", ""), request.user)
        except CentralError as error:
            raise _refuse(error) from error
        return Response(release_data(release), status=201)


class RolloutApproveView(APIView):
    """Approve a release for one tenant."""

    permission_classes = [CentralOnly, has_action("central.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, rollout_id: UUID) -> Response:
        """Approve the rollout, if the tenants before it are done and healthy.

        Args:
            request: The incoming DRF request.
            rollout_id: Primary key of the rollout, taken from the URL.

        Returns:
            The release with its rollouts.
        """
        rollout = Rollout.objects.select_related("release", "tenant").filter(pk=rollout_id).first()
        if rollout is None:
            raise Http404
        try:
            services.approve_rollout(rollout, request.user)
        except CentralError as error:
            raise _refuse(error) from error
        return Response(release_data(rollout.release))


class FeedView(APIView):
    """The recent events and alert changes, newest first."""

    permission_classes = [CentralOnly, has_action("central.view")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """The last 100 events and the last 50 alert changes.

        Args:
            request: The incoming DRF request.

        Returns:
            Events and alerts.
        """
        events = TenantEvent.objects.select_related("tenant")[:100]
        alerts = AlertLog.objects.select_related("tenant")[:50]
        return Response(
            {
                "events": [
                    {
                        "id": str(e.pk),
                        "tenant": e.tenant.name,
                        "type": e.type,
                        "occurred_at": e.occurred_at,
                    }
                    for e in events
                ],
                "alerts": [
                    {
                        "id": str(a.pk),
                        "tenant": a.tenant.name,
                        "state": a.state,
                        "previous_state": a.previous_state,
                        "at": a.created_at,
                    }
                    for a in alerts
                ],
            }
        )


def central_metrics(request: HttpRequest) -> HttpResponse:
    """Tenant health as Prometheus text, for the central observability stack.

    Needs ``Authorization: Bearer <METRICS_TOKEN>``; off when no token is set.

    Args:
        request: The incoming Django request.

    Returns:
        The metrics text, or an error when the token is wrong or unset.
    """
    token = settings.METRICS_TOKEN
    if not settings.CENTRAL_ADMIN_ENABLED or not token:
        return HttpResponse(status=404)
    given = request.headers.get("Authorization", "").removeprefix("Bearer ")
    if not hmac.compare_digest(given.encode(), token.encode()):
        return HttpResponse(status=403)
    lines = [
        "# HELP tenant_up 1 when the tenant is healthy.",
        "# TYPE tenant_up gauge",
        "# HELP tenant_silent 1 when the tenant has stopped sending heartbeats.",
        "# TYPE tenant_silent gauge",
        "# HELP tenant_outbox_waiting Events waiting at the tenant to be sent here.",
        "# TYPE tenant_outbox_waiting gauge",
    ]
    for tenant in Tenant.objects.filter(status=Tenant.ACTIVE):
        state = services.health_state(tenant)
        label = f'tenant="{tenant.slug}",version="{tenant.version}"'
        lines.append(f"tenant_up{{{label}}} {int(state == services.HEALTHY)}")
        lines.append(f"tenant_silent{{{label}}} {int(state == services.SILENT)}")
        lines.append(f"tenant_outbox_waiting{{{label}}} {tenant.queue_size}")
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4")
