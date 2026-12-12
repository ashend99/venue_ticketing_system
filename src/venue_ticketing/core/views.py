"""Core API views."""

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import TenantSettings
from .serializers import DisplaySettingsSerializer


class DisplaySettingsView(APIView):
    """Public display settings: currency format and time zone. Contains nothing private."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses=DisplaySettingsSerializer)
    def get(self, request: Request) -> Response:
        """Return the tenant's display settings.

        Args:
            request: The incoming DRF request.

        Returns:
            The tenant name, currency and time zone.
        """
        return Response(DisplaySettingsSerializer(TenantSettings.load()).data)
