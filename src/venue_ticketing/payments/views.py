"""The provider's webhook, and the fake provider's pay page for development."""

from typing import Any

from django.conf import settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Payment
from .providers import FAILED, SUCCEEDED, FakeProvider, InvalidSignatureError, get_provider
from .services import UNKNOWN_SESSION, handle_event


class WebhookView(APIView):
    """Receives provider notifications. Authenticated only by the provider's signature."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Verify, then process. A repeat is a harmless 200; a bad signature is a 400.

        Args:
            request: The incoming DRF request holding the raw body and signature header.

        Returns:
            200 for a processed or repeated event, 400 for a bad signature, 404 for a session
            not known here (so the provider sends it again).
        """
        provider = get_provider()
        headers = dict(request.headers.items())
        try:
            event = provider.verify_webhook(headers, request.body)
        except InvalidSignatureError:
            return Response({"detail": "Invalid signature."}, status=400)
        result = handle_event(event, provider.name)
        return Response({"result": result}, status=404 if result == UNKNOWN_SESSION else 200)


class FakePayView(APIView):
    """Development only: the buyer's 'pay' or 'fail' click on the fake hosted page."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, session_id: str) -> Response:
        """Send ourselves the signed notification the real provider would send.

        Args:
            request: The incoming DRF request.
            session_id: The fake checkout session ID from the URL.

        Returns:
            A response saying what happened to the payment.
        """
        provider = get_provider()
        if not settings.DEBUG or not isinstance(provider, FakeProvider):
            return Response(status=404)
        payment = Payment.objects.filter(session_id=session_id).first()
        if payment is None:
            return Response(status=404)
        outcome: Any = request.data.get("outcome", "pay")
        headers, body = provider.make_webhook(
            session_id,
            payment.amount_minor,
            payment.currency_code,
            SUCCEEDED if outcome == "pay" else FAILED,
        )
        event = provider.verify_webhook(headers, body)
        return Response(
            {"result": handle_event(event, provider.name), "order": str(payment.order_id)}
        )
