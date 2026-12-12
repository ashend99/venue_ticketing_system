"""Sign-in and sign-out endpoints. The admin panel uses a secure session cookie."""

from typing import cast

from django.contrib.auth import login, logout
from django.middleware.csrf import get_token
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .models import User
from .serializers import LoginResponseSerializer, LoginSerializer, UserSerializer
from .services import InvalidCredentials, authenticate_password

INVALID_MESSAGE = "The email or password is wrong, or the account is temporarily unavailable."


class CsrfView(APIView):
    """Sets the CSRF cookie so the single-page admin panel can send it back on later requests."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses={204: OpenApiResponse(description="Cookie set")})
    def get(self, request: Request) -> Response:
        """Set the cookie and return nothing."""
        get_token(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class LoginView(APIView):
    """Sign in with an email and password."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(
        request=LoginSerializer,
        responses={200: LoginResponseSerializer, 401: OpenApiResponse(description="Rejected")},
    )
    def post(self, request: Request) -> Response:
        """Check the password. Accounts with a second step are not signed in yet."""
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = authenticate_password(
                serializer.validated_data["email"], serializer.validated_data["password"]
            )
        except InvalidCredentials:
            return Response({"detail": INVALID_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)

        if user.second_step_required:
            # The second step is completed by a later endpoint. Nothing is signed in until then.
            return Response({"status": "second_step_required"})

        login(request._request, user, backend="django.contrib.auth.backends.ModelBackend")
        return Response({"status": "ok", "user": UserSerializer(user).data})


class LogoutView(APIView):
    """Sign out and end the session."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: OpenApiResponse(description="Signed out")})
    def post(self, request: Request) -> Response:
        """End the session."""
        logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """Who is signed in."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UserSerializer)
    def get(self, request: Request) -> Response:
        """Return the signed-in user."""
        return Response(UserSerializer(cast(User, request.user)).data)
