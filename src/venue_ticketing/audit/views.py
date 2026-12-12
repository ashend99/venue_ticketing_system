"""Reading the audit log."""

from typing import Any

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.pagination import LimitOffsetPagination

from venue_ticketing.access.permissions import has_action

from .models import AuditEntry


class AuditEntrySerializer(serializers.ModelSerializer[AuditEntry]):
    """An audit entry as shown in the log."""

    class Meta:
        model = AuditEntry
        fields = [
            "id",
            "created_at",
            "actor_email",
            "action",
            "target_type",
            "target_id",
            "summary",
            "details",
        ]
        read_only_fields = fields


class AuditPagination(LimitOffsetPagination):
    """Newest first, 50 at a time, never more than 200."""

    default_limit = 50
    max_limit = 200


class AuditListView(ListAPIView[AuditEntry]):
    """The audit log, filtered by action, person or target."""

    permission_classes = [has_action("audit.view")]
    serializer_class = AuditEntrySerializer
    pagination_class = AuditPagination

    @extend_schema(responses=AuditEntrySerializer(many=True))
    def get(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        """Return one page of entries.

        Args:
            request: The incoming DRF request.
            args: Extra positional arguments from the router.
            kwargs: Extra keyword arguments from the router.

        Returns:
            One page of audit entries.
        """
        return super().get(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[AuditEntry]:
        """Apply the optional filters from the query string.

        Returns:
            The filtered audit entries.
        """
        entries = AuditEntry.objects.all()
        params = self.request.query_params
        if action := params.get("action"):
            entries = entries.filter(action__startswith=action)
        if actor := params.get("actor"):
            entries = entries.filter(actor_email__iexact=actor)
        if target_type := params.get("target_type"):
            entries = entries.filter(target_type=target_type)
        if target_id := params.get("target_id"):
            entries = entries.filter(target_id=target_id)
        return entries
