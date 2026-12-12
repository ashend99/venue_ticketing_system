"""API representations for sign-in."""

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from venue_ticketing.access.services import permissions_of

from .models import User


class LoginSerializer(serializers.Serializer[dict[str, str]]):
    """The email and password sent to sign in."""

    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False, style={"input_type": "password"})


class UserSerializer(serializers.ModelSerializer[User]):
    """The signed-in user, with their role and what that role may do."""

    second_step_required = serializers.BooleanField(read_only=True)
    role = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "name", "second_step_required", "role", "permissions"]
        read_only_fields = fields

    @extend_schema_field(serializers.DictField(child=serializers.CharField()))
    def get_role(self, user: User) -> dict[str, str]:
        """The role's key and name.

        Args:
            user: The user being serialised.

        Returns:
            The role's key and name.
        """
        return {"key": user.role.key, "name": user.role.name}

    @extend_schema_field(serializers.DictField(child=serializers.CharField()))
    def get_permissions(self, user: User) -> dict[str, str]:
        """Every action with its mode: allowed, needs_approval or not_allowed.

        Args:
            user: The user being serialised.

        Returns:
            A map of action key to mode.
        """
        modes = permissions_of(user.role)
        # The central screens exist only in the central admin deployment, so a tenant's owner
        # never sees them even though the owner role carries the actions.
        if not settings.CENTRAL_ADMIN_ENABLED:
            modes = {
                k: ("not_allowed" if k.startswith("central.") else v) for k, v in modes.items()
            }
        return modes


class LoginResponseSerializer(serializers.Serializer[dict[str, object]]):
    """What sign-in answers: a status and, once fully signed in, the user."""

    status = serializers.ChoiceField(choices=["ok", "second_step_required", "enrolment_required"])
    user = UserSerializer(required=False)


class CodeSerializer(serializers.Serializer[dict[str, str]]):
    """A one-time code or a recovery code."""

    code = serializers.CharField(max_length=32, trim_whitespace=True)


class EnrolmentSerializer(serializers.Serializer[dict[str, str]]):
    """What the user adds to an authenticator app."""

    secret = serializers.CharField()
    otpauth_uri = serializers.CharField()


class RecoveryCodesSerializer(serializers.Serializer[dict[str, object]]):
    """The recovery codes, shown once when the app is confirmed."""

    recovery_codes = serializers.ListField(child=serializers.CharField())
    user = UserSerializer(required=False)


class AcceptInvitationSerializer(serializers.Serializer[dict[str, str]]):
    """What a new staff member sends to accept an invitation."""

    token = serializers.CharField(max_length=200)
    password = serializers.CharField(trim_whitespace=False, style={"input_type": "password"})
    name = serializers.CharField(max_length=200, required=False, allow_blank=True)
