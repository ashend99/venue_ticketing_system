"""Scanner endpoints (device token) and the staff endpoints for scanners and manual entry."""

from typing import Any, cast
from uuid import UUID

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from venue_ticketing.access.permissions import feature_on, has_action
from venue_ticketing.accounts.models import User

from . import scanning
from .models import ScannerDevice
from .scanning import ScanError


class ScanErrorsMixin:
    """Answers scan rule violations the way the screens expect."""

    def handle_exception(self, exc: Exception) -> Response:
        """Turn a scan error into a 4xx answer with a code and a message.

        Args:
            exc: The exception raised while handling the request.

        Returns:
            A response with code and detail for scan errors; others go to the default handler.
        """
        if isinstance(exc, ScanError):
            return Response({"code": exc.code, "detail": exc.detail}, status=exc.status)
        return super().handle_exception(exc)  # type: ignore[misc]


class DeviceUser:
    """Stands in for a user on scanner requests, which have a device and no account."""

    is_authenticated = True


class DeviceAuthentication(BaseAuthentication):
    """Reads ``Authorization: Device <token>``. A revoked device is refused at once."""

    def authenticate(self, request: Request) -> tuple[DeviceUser, ScannerDevice] | None:
        """Find the active device for the token.

        Args:
            request: The incoming DRF request.

        Returns:
            The stand-in user and the device, or None when no device header was sent.
        """
        header = request.headers.get("Authorization", "")
        if not header.startswith("Device "):
            return None
        device = scanning.device_for_token(header[7:].strip())
        if device is None:
            raise AuthenticationFailed("This scanner is not paired or was revoked.")
        return DeviceUser(), device

    def authenticate_header(self, request: Request) -> str:
        """Make a missing or bad token answer 401 rather than 403.

        Args:
            request: The incoming DRF request.

        Returns:
            The scheme name for the WWW-Authenticate header.
        """
        return "Device"


class IsDevice(BasePermission):
    """Only a paired scanner may call the scan endpoints."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        """Check that the request came with a valid device token.

        Args:
            request: The incoming DRF request.
            view: The view being accessed.

        Returns:
            True when a device authenticated the request.
        """
        return isinstance(request.auth, ScannerDevice)


class ScannerView(ScanErrorsMixin, APIView):
    """Base for the endpoints a paired scanner calls."""

    authentication_classes = [DeviceAuthentication]
    permission_classes = [feature_on("scanning"), IsDevice]


class PairInput(serializers.Serializer[Any]):
    """The one-time code typed or scanned on the device."""

    code = serializers.CharField(max_length=40)


class PairView(ScanErrorsMixin, APIView):
    """Swap a one-time pairing code for a device token."""

    authentication_classes: list[Any] = []
    permission_classes: list[Any] = [feature_on("scanning")]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "scanner_pair"

    @extend_schema(request=PairInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Pair the device. The code works once and runs out after 10 minutes.

        Args:
            request: The incoming DRF request.

        Returns:
            The device name and its token, shown once.
        """
        data = PairInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(scanning.pair(data.validated_data["code"]), status=201)


class ScanInput(serializers.Serializer[Any]):
    """A code read from a ticket, and the showing the scanner is set to."""

    occurrence = serializers.UUIDField()
    token = serializers.CharField(max_length=300)


class ScanShowingsView(ScannerView):
    """Today's showings, for the scanner's list."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """The showings that are open for entry or open soon.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of showings, soonest first.
        """
        return Response(scanning.showings_for_scanner())


class ScanValidateView(ScannerView):
    """Look at a ticket without using it."""

    @extend_schema(request=ScanInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Say whether the ticket could enter now. Nothing is changed.

        Args:
            request: The incoming DRF request.

        Returns:
            Accepted with the seat, or refused with the reason.
        """
        data = ScanInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        return Response(scanning.validate(v["occurrence"], v["token"]))


class ScanRedeemView(ScannerView):
    """Use a ticket once."""

    @extend_schema(request=ScanInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Admit the ticket, or refuse it with the reason. Every attempt is logged.

        Args:
            request: The incoming DRF request.

        Returns:
            Accepted with the seat, or refused with the reason and its details.
        """
        data = ScanInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        return Response(
            scanning.redeem(cast(ScannerDevice, request.auth), v["occurrence"], v["token"])
        )


# ---- staff --------------------------------------------------------------------------------------


class StaffScanView(ScanErrorsMixin, APIView):
    """Base for staff endpoints about scanning."""


class NewCodeInput(serializers.Serializer[Any]):
    """What to call the device about to be paired."""

    name = serializers.CharField(max_length=100)


class ScannerListView(StaffScanView):
    """List scanner devices, or make a pairing code."""

    permission_classes = [feature_on("scanning"), has_action("scanner.manage")]

    @extend_schema(operation_id="admin_scanners_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """All devices, newest first.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of devices with their pairing and last-seen times.
        """
        rows = ScannerDevice.objects.order_by("-paired_at")
        return Response([scanning.device_data(d) for d in rows])

    @extend_schema(request=NewCodeInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Make a one-time code for pairing a new device.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the code (shown once) and when it runs out.
        """
        data = NewCodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(
            scanning.create_pairing_code(cast(User, request.user), data.validated_data["name"]),
            status=201,
        )


class ScannerRevokeView(StaffScanView):
    """Stop a device from scanning."""

    permission_classes = [feature_on("scanning"), has_action("scanner.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, device_id: UUID) -> Response:
        """Revoke the device. Its next request is refused.

        Args:
            request: The incoming DRF request.
            device_id: Primary key of the device, taken from the URL.

        Returns:
            The device after revoking.
        """
        device = scanning.revoke(cast(User, request.user), device_id)
        return Response(scanning.device_data(device))


class TicketSearchView(StaffScanView):
    """Find a ticket by name, email or order reference."""

    permission_classes = [feature_on("scanning"), has_action("ticket.admit_manual")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Up to 30 tickets matching ``q``.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of tickets with their showing and status.
        """
        return Response(scanning.find_tickets(request.query_params.get("q", "")))


class AdmitInput(serializers.Serializer[Any]):
    """Why a ticket is admitted by hand."""

    reason = serializers.CharField(max_length=300)


class TicketAdmitView(StaffScanView):
    """Admit a ticket by hand."""

    permission_classes = [feature_on("scanning"), has_action("ticket.admit_manual")]

    @extend_schema(request=AdmitInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, ticket_id: UUID) -> Response:
        """Use the ticket up, with the reason recorded.

        Args:
            request: The incoming DRF request.
            ticket_id: Primary key of the ticket, taken from the URL.

        Returns:
            The admitted seat and showing.
        """
        data = AdmitInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(
            scanning.admit_manually(
                cast(User, request.user), ticket_id, data.validated_data["reason"]
            )
        )
