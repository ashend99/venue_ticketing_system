"""Managing the staff list: invite, change role, deactivate. Needs ``staff.manage``."""

from typing import Any, cast

from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.catalog import OWNER
from venue_ticketing.access.models import Role
from venue_ticketing.access.permissions import has_action
from venue_ticketing.audit.services import record

from . import invitations
from .emails import send_invitation_email
from .models import Invitation, User


class StaffSerializer(serializers.ModelSerializer[User]):
    """A staff member as shown in the staff list."""

    role = serializers.CharField(source="role.key", read_only=True)
    role_name = serializers.CharField(source="role.name", read_only=True)
    has_authenticator = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "name", "role", "role_name", "is_active", "has_authenticator"]
        read_only_fields = fields

    def get_has_authenticator(self, user: User) -> bool:
        """True when the person finished setting up an authenticator app.

        Args:
            user: The staff member being serialised.

        Returns:
            True when an authenticator is set up.
        """
        device = getattr(user, "totp_device", None)
        return bool(device and device.is_confirmed)


class InvitationSerializer(serializers.ModelSerializer[Invitation]):
    """A pending invitation."""

    role = serializers.CharField(source="role.key", read_only=True)

    class Meta:
        model = Invitation
        fields = ["id", "email", "name", "role", "expires_at", "accepted_at"]
        read_only_fields = fields


class InviteRequestSerializer(serializers.Serializer[Any]):
    """Who to invite and as what."""

    email = serializers.EmailField()
    name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())


class StaffUpdateSerializer(serializers.Serializer[Any]):
    """Change someone's role or switch their account on or off."""

    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all(), required=False)
    is_active = serializers.BooleanField(required=False)


class StaffListView(APIView):
    """List staff and pending invitations."""

    permission_classes = [has_action("staff.manage")]

    @extend_schema(responses=StaffSerializer(many=True))
    def get(self, request: Request) -> Response:
        """Return all staff, and the invitations not yet accepted.

        Args:
            request: The incoming DRF request.

        Returns:
            The staff and the open invitations.
        """
        staff = User.objects.select_related("role", "totp_device").order_by("email")
        pending = Invitation.objects.filter(accepted_at__isnull=True).select_related("role")
        return Response(
            {
                "staff": StaffSerializer(staff, many=True).data,
                "invitations": InvitationSerializer(pending, many=True).data,
            }
        )


class InviteView(APIView):
    """Invite someone to join the staff."""

    permission_classes = [has_action("staff.manage")]

    @extend_schema(request=InviteRequestSerializer, responses={201: InvitationSerializer})
    def post(self, request: Request) -> Response:
        """Create the invitation and email the link.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the invitation.
        """
        serializer = InviteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data
        try:
            with transaction.atomic():
                invitation, token = invitations.create_invitation(
                    data["email"],
                    role=data["role"],
                    name=data.get("name", ""),
                    invited_by=cast(User, request.user),
                )
                record(
                    cast(User, request.user),
                    "staff.invited",
                    f"Invited {invitation.email} as {invitation.role.name}",
                    invitation,
                )
        except invitations.AlreadyStaffError:
            return Response(
                {"detail": "That person is already on the staff."},
                status=status.HTTP_409_CONFLICT,
            )
        send_invitation_email(invitation, token)
        return Response(InvitationSerializer(invitation).data, status=status.HTTP_201_CREATED)


class StaffDetailView(APIView):
    """Change one staff member."""

    permission_classes = [has_action("staff.manage")]

    @extend_schema(
        request=StaffUpdateSerializer,
        responses={200: StaffSerializer, 400: OpenApiResponse(description="Not allowed")},
    )
    def patch(self, request: Request, user_id: str) -> Response:
        """Change the role and/or the active flag, keeping at least one active owner.

        Args:
            request: The incoming DRF request.
            user_id: Primary key of the staff member, taken from the URL.

        Returns:
            The staff member after the change.
        """
        target = User.objects.select_related("role").filter(pk=user_id).first()
        if target is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = StaffUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data

        if target.pk == request.user.pk:
            return Response(
                {"detail": "You cannot change your own role or access."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        loses_owner = target.role.key == OWNER and (
            ("role" in data and data["role"].key != OWNER) or data.get("is_active") is False
        )
        if (
            loses_owner
            and not User.objects.filter(role__key=OWNER, is_active=True)
            .exclude(pk=target.pk)
            .exists()
        ):
            return Response(
                {"detail": "There must always be at least one active owner."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            old_role = target.role.name
            if "role" in data:
                target.role = data["role"]
            if "is_active" in data:
                target.is_active = data["is_active"]
            target.save()
            record(
                cast(User, request.user),
                "staff.updated",
                f"Changed {target.email}",
                target,
                {"role": [old_role, target.role.name], "is_active": target.is_active},
            )
        return Response(StaffSerializer(target).data)
