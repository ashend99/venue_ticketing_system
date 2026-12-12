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

    status = serializers.ChoiceField(choices=["ok", "second_step_required"])
    user = UserSerializer(required=False)
