"""Sign-in and sign-out endpoints. The admin panel uses a secure session cookie."""

from typing import cast

from django.conf import settings
from django.contrib.auth import login, logout
from django.core.exceptions import ValidationError
from django.middleware.csrf import get_token
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import invitations, second_step
from .models import User
from .serializers import (
    AcceptInvitationSerializer,
    CodeSerializer,
    EnrolmentSerializer,
    LoginResponseSerializer,
    LoginSerializer,
    RecoveryCodesSerializer,
    UserSerializer,
)
from .services import InvalidCredentials, authenticate_password, locked_error

PENDING_USER_KEY = "pending_second_step_user"
PENDING_TIME_KEY = "pending_second_step_at"
PENDING_MESSAGE = "Sign in with your password first."


def _remember_pending(request: Request, user: User) -> None:
    """Remember in the session that this user passed the password check.

    Args:
        request: The incoming DRF request.
        user: The user who passed the password check.
    """
    request.session[PENDING_USER_KEY] = str(user.pk)
    request.session[PENDING_TIME_KEY] = timezone.now().timestamp()


def _forget_pending(request: Request) -> None:
    """Clear the half-finished sign-in from the session.

    Args:
        request: The incoming DRF request.
    """
    request.session.pop(PENDING_USER_KEY, None)
    request.session.pop(PENDING_TIME_KEY, None)


def _pending_user(request: Request) -> User | None:
    """Return the user who passed the password check a moment ago, if any.

    Args:
        request: The incoming DRF request.

    Returns:
        The user, or None when none is pending or the time ran out.
    """
    user_id = request.session.get(PENDING_USER_KEY)
    started = request.session.get(PENDING_TIME_KEY)
    if not user_id or started is None:
        return None
    if timezone.now().timestamp() - started > settings.SECOND_STEP_PENDING_SECONDS:
        _forget_pending(request)
        return None
    return User.objects.filter(pk=user_id, is_active=True).first()


def _acting_user(request: Request) -> User | None:
    """The signed-in user, or the user waiting to finish the second step.

    Args:
        request: The incoming DRF request.

    Returns:
        The user, or None.
    """
    if request.user.is_authenticated:
        return request.user
    return _pending_user(request)


def _sign_in(request: Request, user: User) -> Response:
    """Complete the sign-in and start a fresh session.

    Args:
        request: The incoming DRF request.
        user: The user to sign in.

    Returns:
        The signed-in user's data.
    """
    _forget_pending(request)
    login(request._request, user, backend="django.contrib.auth.backends.ModelBackend")
    return Response({"status": "ok", "user": UserSerializer(user).data})


INVALID_MESSAGE = "The email or password is wrong, or the account is temporarily unavailable."


class CsrfView(APIView):
    """Sets the CSRF cookie so the single-page admin panel can send it back on later requests."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses={204: OpenApiResponse(description="Cookie set")})
    def get(self, request: Request) -> Response:
        """Set the cookie and return nothing.

        Args:
            request: The incoming DRF request.

        Returns:
            An empty 204 response with the CSRF cookie set.
        """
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
        """Check the password. Accounts with a second step are not signed in yet.

        Args:
            request: The incoming DRF request.

        Returns:
            The user's data, or a note that a second step is needed.
        """
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = authenticate_password(
                serializer.validated_data["email"], serializer.validated_data["password"]
            )
        except InvalidCredentials as refused:
            return Response(
                {
                    "code": refused.code,
                    "detail": refused.detail,
                    "retry_after_seconds": refused.retry_after_seconds,
                    "attempts_left": refused.attempts_left,
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # The role demands it, or the user chose to set it up: either way it is then required.
        needs_step = user.second_step_required or second_step.has_confirmed_device(user)
        if settings.SECOND_STEP_ENABLED and needs_step:
            # Nothing is signed in until the second step is done. The session only remembers
            # that the password was right, for a short time.
            _remember_pending(request, user)
            if second_step.has_confirmed_device(user):
                return Response({"status": "second_step_required"})
            return Response({"status": "enrolment_required"})

        return _sign_in(request, user)


class LogoutView(APIView):
    """Sign out and end the session."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: OpenApiResponse(description="Signed out")})
    def post(self, request: Request) -> Response:
        """End the session.

        Args:
            request: The incoming DRF request.

        Returns:
            An empty 204 response.
        """
        logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """Who is signed in."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UserSerializer)
    def get(self, request: Request) -> Response:
        """Return the signed-in user.

        Args:
            request: The incoming DRF request.

        Returns:
            The signed-in user with their role and permissions.
        """
        return Response(UserSerializer(cast(User, request.user)).data)


class SecondStepView(APIView):
    """Finish signing in with a one-time code or a recovery code."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "second_step"

    @extend_schema(
        request=CodeSerializer,
        responses={200: LoginResponseSerializer, 401: OpenApiResponse(description="Rejected")},
    )
    def post(self, request: Request) -> Response:
        """Check the code and sign the user in.

        Args:
            request: The incoming DRF request.

        Returns:
            The signed-in user's data.
        """
        serializer = CodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = _pending_user(request)
        if user is None:
            return Response({"detail": PENDING_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)
        if user.is_locked():
            locked = locked_error(user, timezone.now())
            return Response(
                {
                    "code": locked.code,
                    "detail": locked.detail,
                    "retry_after_seconds": locked.retry_after_seconds,
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )
        try:
            second_step.verify_second_step(user, serializer.validated_data["code"])
        except second_step.SecondStepError:
            user.register_failed_login()
            return Response({"detail": INVALID_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)
        user.reset_failed_logins()
        return _sign_in(request, user)


class TotpSetupView(APIView):
    """Start setting up an authenticator app. Works while signing in or when already signed in."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "second_step"

    @extend_schema(request=None, responses={200: EnrolmentSerializer})
    def post(self, request: Request) -> Response:
        """Return the secret and the link for the authenticator app.

        Args:
            request: The incoming DRF request.

        Returns:
            The authenticator secret and the link to add it.
        """
        user = _acting_user(request)
        if user is None:
            return Response({"detail": PENDING_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)
        try:
            enrolment = second_step.begin_enrolment(user)
        except second_step.SecondStepError as error:
            return Response({"detail": str(error)}, status=status.HTTP_409_CONFLICT)
        return Response({"secret": enrolment.secret, "otpauth_uri": enrolment.otpauth_uri})


class TotpConfirmView(APIView):
    """Confirm the authenticator app with a first code. Returns the recovery codes once."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "second_step"

    @extend_schema(request=CodeSerializer, responses={200: RecoveryCodesSerializer})
    def post(self, request: Request) -> Response:
        """Confirm the setup and, for someone still signing in, finish signing in.

        Args:
            request: The incoming DRF request.

        Returns:
            A response saying the setup is confirmed, with the user when sign-in finished.
        """
        serializer = CodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        signed_in = request.user.is_authenticated
        user = _acting_user(request)
        if user is None:
            return Response({"detail": PENDING_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED)
        try:
            codes = second_step.confirm_enrolment(user, serializer.validated_data["code"])
        except second_step.SecondStepError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        body: dict[str, object] = {"recovery_codes": codes}
        if not signed_in:
            _sign_in(request, user)
            body["user"] = UserSerializer(user).data
        return Response(body)


class AcceptInvitationView(APIView):
    """Accept an emailed invitation: choose a password and create the staff account."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "invitation"

    @extend_schema(
        request=AcceptInvitationSerializer,
        responses={201: OpenApiResponse(description="Account created; now sign in")},
    )
    def post(self, request: Request) -> Response:
        """Create the account. The new user signs in afterwards in the usual way.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new user.
        """
        serializer = AcceptInvitationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            invitations.accept_invitation(data["token"], data["password"], data.get("name", ""))
        except invitations.InvalidInvitationError:
            return Response(
                {"detail": "This invitation link is not valid any more."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ValidationError as error:
            return Response({"password": error.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"status": "created"}, status=status.HTTP_201_CREATED)
