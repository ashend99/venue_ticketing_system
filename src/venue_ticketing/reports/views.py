"""Report endpoints for staff. Money, exports and contact exports are separate permissions."""

import contextlib
from datetime import date, timedelta
from typing import Any, cast
from uuid import UUID

from django.db import transaction
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from kombu.exceptions import OperationalError
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.catalog import ALLOWED, NEEDS_APPROVAL
from venue_ticketing.access.permissions import feature_on
from venue_ticketing.access.services import mode_for
from venue_ticketing.accounts.models import User
from venue_ticketing.booking.staff import authorise
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import tenant_today

from . import exports, services
from .models import ExportJob
from .tasks import build_export

MONEY = "report.view_sales"
# Seats filled and entry are visible to people who sell as well as to those who see sales.
SEATS = ("report.view_sales", "order.sell_desk")


def _allowed(user: User, *actions: str) -> bool:
    """Whether the user may do at least one of the actions outright.

    Args:
        user: The signed-in user.
        actions: Permission action keys.

    Returns:
        True when any is allowed.
    """
    return any(mode_for(user, a) == ALLOWED for a in actions)


def needs_any(*actions: str) -> type[BasePermission]:
    """A permission class that lets in users with at least one of the actions allowed.

    Args:
        actions: Permission action keys.

    Returns:
        The permission class.
    """

    class NeedsAny(BasePermission):
        """Signed in, with one of the actions allowed."""

        def has_permission(self, request: Request, view: APIView) -> bool:
            """Check the signed-in user's modes.

            Args:
                request: The incoming DRF request.
                view: The view being accessed.

            Returns:
                True when any action is allowed.
            """
            user = request.user
            return bool(user and user.is_authenticated) and _allowed(cast(User, user), *actions)

    return NeedsAny


class RangeInput(serializers.Serializer[Any]):
    """A range of tenant days; the default is the last 7 days including today."""

    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)
    group = serializers.ChoiceField(
        choices=["day", "occurrence", "channel", "tier"], required=False, default="day"
    )


def _range(request: Request) -> tuple[date, date, str]:
    """Read the day range and grouping from the query string.

    Args:
        request: The incoming DRF request.

    Returns:
        First day, last day and the grouping.
    """
    data = RangeInput(data=request.query_params)
    data.is_valid(raise_exception=True)
    v = data.validated_data
    today = tenant_today(TenantSettings.load().time_zone, db_now())
    date_to = v.get("date_to", today)
    date_from = v.get("date_from", date_to - timedelta(days=6))
    if date_to < date_from or (date_to - date_from).days > exports.MAX_DAYS:
        raise serializers.ValidationError("Choose a range of up to a year.")
    return date_from, date_to, v["group"]


class OverviewView(APIView):
    """Today at a glance. Money is left out for roles that may not see it."""

    permission_classes = [feature_on("reports"), needs_any(*SEATS)]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Today's figures, upcoming seats and what needs attention.

        Args:
            request: The incoming DRF request.

        Returns:
            The overview, without income, refunds or net for roles without ``report.view_sales``.
        """
        data = services.overview()
        if not _allowed(cast(User, request.user), MONEY):
            for field in services.MONEY_FIELDS:
                data["today"].pop(field, None)
        return Response(data)


class SalesView(APIView):
    """Sales by day, showing, channel or price tier."""

    permission_classes = [feature_on("reports"), needs_any(MONEY)]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Rows and totals for the range.

        Args:
            request: The incoming DRF request.

        Returns:
            The rows and their totals.
        """
        date_from, date_to, group = _range(request)
        rows = services.sales(date_from, date_to, group)
        return Response(
            {
                "date_from": date_from,
                "date_to": date_to,
                "rows": rows,
                "totals": services.totals(rows),
            }
        )


class SeatsView(APIView):
    """Seats filled for upcoming showings. No income is shown."""

    permission_classes = [feature_on("reports"), needs_any(*SEATS)]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Sold, held, reserved, blocked and free seats per showing.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of showings with seat counts.
        """
        return Response(services.seats_filled())


class DeskTakingsView(APIView):
    """Each staff member's cash and card takings, and sales by channel."""

    permission_classes = [feature_on("reports"), needs_any(MONEY)]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Takings by day, staff member and method, plus sales by channel.

        Args:
            request: The incoming DRF request.

        Returns:
            The takings rows and the channel rows.
        """
        date_from, date_to, _ = _range(request)
        return Response(
            {
                "takings": services.desk_takings(date_from, date_to),
                "channels": services.sales(date_from, date_to, "channel"),
            }
        )


class EntryView(APIView):
    """Scanned against sold for one showing."""

    permission_classes = [feature_on("reports"), needs_any(*SEATS)]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, occurrence_id: UUID) -> Response:
        """Admissions by 15-minute slot.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing, taken from the URL.

        Returns:
            Tickets sold, admitted and the slots.
        """
        return Response(services.entry(occurrence_id))


class ExportInput(serializers.Serializer[Any]):
    """What to export and for which days."""

    kind = serializers.ChoiceField(choices=list(exports.KINDS))
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    approval_id = serializers.UUIDField(required=False)


class ExportListView(APIView):
    """List exports, or ask for one."""

    permission_classes = [feature_on("exports"), IsAuthenticated]

    @extend_schema(operation_id="admin_exports_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Your recent exports (everyone's, for people who may export).

        Args:
            request: The incoming DRF request.

        Returns:
            A list of exports, newest first.
        """
        if not _allowed(cast(User, request.user), "report.export", "report.export_contacts"):
            raise PermissionDenied()
        return Response(
            [exports.job_data(j) for j in ExportJob.objects.order_by("-created_at")[:30]]
        )

    @extend_schema(request=ExportInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Queue an export. Contact exports need their own permission or approval.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the queued export.
        """
        data = ExportInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        user = cast(User, request.user)
        action = exports.KIND_ACTION[v["kind"]]
        with transaction.atomic():
            if mode_for(user, action) not in (ALLOWED, NEEDS_APPROVAL):
                raise PermissionDenied()
            authorise(user, action, str(v["approval_id"]) if v.get("approval_id") else None)
            try:
                job = exports.request_export(user, v["kind"], v["date_from"], v["date_to"])
            except exports.ExportError as error:
                raise serializers.ValidationError(str(error)) from error
        # If the queue is down the job stays queued and can be asked for again.
        with contextlib.suppress(OperationalError):
            build_export.delay(str(job.pk))
        job.refresh_from_db()
        return Response(exports.job_data(job), status=201)


class ExportDownloadView(APIView):
    """Download a finished export before it expires."""

    permission_classes = [feature_on("exports"), IsAuthenticated]

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request: Request, job_id: UUID) -> HttpResponse:
        """The CSV, if the user may export that kind and it has not expired.

        Args:
            request: The incoming DRF request.
            job_id: Primary key of the export, taken from the URL.

        Returns:
            The CSV file.
        """
        job = ExportJob.objects.filter(pk=job_id).first()
        user = cast(User, request.user)
        # Whoever asked (and was approved) may download their own export; others need the action.
        mine = job is not None and job.requested_by_id == user.pk
        if job is None or not (mine or _allowed(user, exports.KIND_ACTION[job.kind])):
            raise PermissionDenied()
        if job.status != ExportJob.READY or (job.expires_at and job.expires_at < db_now()):
            return HttpResponse("This export is not available.", status=410)
        response = HttpResponse(job.content, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{job.filename}"'
        return response
