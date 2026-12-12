"""API representations for sign-in."""

from rest_framework import serializers

from .models import User


class LoginSerializer(serializers.Serializer[dict[str, str]]):
    """The email and password sent to sign in."""

    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False, style={"input_type": "password"})


class UserSerializer(serializers.ModelSerializer[User]):
    """The signed-in user, as the admin panel needs to know them."""

    class Meta:
        model = User
        fields = ["id", "email", "name", "second_step_required"]
        read_only_fields = fields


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
