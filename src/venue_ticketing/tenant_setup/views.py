"""Endpoints for the setup screen."""

from typing import Any, cast

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.permissions import has_action
from venue_ticketing.accounts.models import User
from venue_ticketing.core.api_errors import guarded
from venue_ticketing.core.currency import currency_options
from venue_ticketing.core.models import TenantSettings, TermsVersion
from venue_ticketing.core.timeutils import time_zone_options

from . import services
from .services import SetupError


def _state() -> dict[str, Any]:
    """Build the setup answer.

    Returns:
        A dict with the live flag, checklist items and editable settings.
    """
    settings = TenantSettings.load()
    return {
        "live": settings.went_live_at is not None,
        "items": [
            {
                "key": i.key,
                "label": i.label,
                "required": i.required,
                "done": i.done,
                "available": i.available,
                "hint": i.hint,
            }
            for i in services.checklist()
        ],
        "settings": {field: getattr(settings, field) for field in services.EDITABLE_FIELDS},
        # Every saved version of the terms, newest first.
        "terms_history": [
            {"version": t.version, "text": t.text, "saved_at": t.created_at}
            for t in TermsVersion.objects.all()
        ],
        # The choices for the drop-down menus.
        "options": {"time_zones": time_zone_options(), "currencies": currency_options()},
    }


class SetupView(APIView):
    """The checklist and the organisation settings."""

    permission_classes = [has_action("settings.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Return the checklist.

        Args:
            request: The incoming DRF request.

        Returns:
            The checklist and settings.
        """
        return Response(_state())

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request) -> Response:
        """Change organisation settings.

        Args:
            request: The incoming DRF request.

        Returns:
            The checklist and settings after the change.
        """
        # A DictField refuses anything that is not an object, with a clean 400.
        values = serializers.DictField().run_validation(request.data)
        _, error = guarded(
            lambda: services.update_settings(cast(User, request.user), values), (SetupError,)
        )
        return error or Response(_state())


class GoLiveView(APIView):
    """Go live."""

    permission_classes = [has_action("settings.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Go live, or say what is still open.

        Args:
            request: The incoming DRF request.

        Returns:
            The new state, or the steps still open.
        """
        _, error = guarded(lambda: services.go_live(cast(User, request.user)), (SetupError,))
        return error or Response(_state())
