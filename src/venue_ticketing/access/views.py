"""Endpoints for managing roles. Only people allowed ``role.manage`` can use them."""

from typing import Any, cast

from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record

from .catalog import ACTIONS
from .models import Role
from .permissions import has_action
from .serializers import (
    RoleCreateSerializer,
    RoleListSerializer,
    RoleResetSerializer,
    RoleSerializer,
    RoleUpdateSerializer,
)
from .services import (
    RoleError,
    create_role,
    delete_role,
    permissions_of,
    reset_permissions,
    set_permissions,
    update_role,
)


def _refused(error: RoleError) -> Response:
    """Turn a role rule violation into an answer.

    Args:
        error: The refusal to explain.

    Returns:
        A 400 response with the error message.
    """
    return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)


class RoleListView(APIView):
    """List roles with their permissions, or create a role by copying another."""

    permission_classes = [has_action("role.manage")]

    @extend_schema(responses=RoleListSerializer)
    def get(self, request: Request) -> Response:
        """Return the action catalog and every role.

        Args:
            request: The incoming DRF request.

        Returns:
            The action catalog and all roles.
        """
        actions = [
            {
                "key": spec.key,
                "label": spec.label,
                "group": spec.group,
                "valid_modes": list(spec.valid_modes),
            }
            for spec in ACTIONS
        ]
        roles = RoleSerializer(Role.objects.order_by("-built_in", "name"), many=True).data
        return Response({"actions": actions, "roles": roles})

    @extend_schema(request=RoleCreateSerializer, responses={201: RoleSerializer})
    def post(self, request: Request) -> Response:
        """Create a role by copying an existing one.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new role.
        """
        serializer = RoleCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data
        try:
            with transaction.atomic():
                role = create_role(
                    data["name"], data["copy_from"], data.get("requires_second_step")
                )
                record(cast(User, request.user), "role.created", f"Created role {role.name}", role)
        except RoleError as error:
            return _refused(error)
        return Response(RoleSerializer(role).data, status=status.HTTP_201_CREATED)


class RoleDetailView(APIView):
    """Change or delete one role."""

    permission_classes = [has_action("role.manage")]

    @extend_schema(request=RoleUpdateSerializer, responses={200: RoleSerializer})
    def patch(self, request: Request, role_id: str) -> Response:
        """Change the name, the second-step rule and/or several permissions at once.

        Args:
            request: The incoming DRF request.
            role_id: Primary key of the role, taken from the URL.

        Returns:
            The role after the change.
        """
        role = Role.objects.filter(pk=role_id).first()
        if role is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = RoleUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data
        before = permissions_of(role)
        try:
            with transaction.atomic():
                update_role(role, data.get("name"), data.get("requires_second_step"))
                if "permissions" in data:
                    set_permissions(role, data["permissions"])
                changed = {
                    action: {"from": before[action], "to": mode}
                    for action, mode in permissions_of(role).items()
                    if before[action] != mode
                }
                record(
                    cast(User, request.user),
                    "role.updated",
                    f"Changed role {role.name}",
                    role,
                    {
                        "permissions": changed,
                        "fields": sorted(k for k in data if k != "permissions"),
                    },
                )
        except RoleError as error:
            return _refused(error)
        role.refresh_from_db()
        return Response(RoleSerializer(role).data)

    @extend_schema(responses={204: OpenApiResponse(description="Deleted")})
    def delete(self, request: Request, role_id: str) -> Response:
        """Delete a role the tenant made, if nobody has it.

        Args:
            request: The incoming DRF request.
            role_id: Primary key of the role, taken from the URL.

        Returns:
            An empty 204 response.
        """
        role = Role.objects.filter(pk=role_id).first()
        if role is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        name = role.name
        try:
            with transaction.atomic():
                record(cast(User, request.user), "role.deleted", f"Deleted role {name}", role)
                delete_role(role)
        except RoleError as error:
            return _refused(error)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RoleResetView(APIView):
    """Put a built-in role back to the platform defaults."""

    permission_classes = [has_action("role.manage")]

    @extend_schema(request=RoleResetSerializer, responses={200: RoleSerializer})
    def post(self, request: Request, role_id: str) -> Response:
        """Reset one action, or the whole role when no action is given.

        Args:
            request: The incoming DRF request.
            role_id: Primary key of the role, taken from the URL.

        Returns:
            The role after the reset.
        """
        role = Role.objects.filter(pk=role_id).first()
        if role is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = RoleResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data.get("action")
        try:
            with transaction.atomic():
                reset_permissions(role, action)
                record(
                    cast(User, request.user),
                    "role.reset",
                    f"Reset role {role.name} to the defaults",
                    role,
                    {"action": action},
                )
        except RoleError as error:
            return _refused(error)
        role.refresh_from_db()
        return Response(RoleSerializer(role).data)
