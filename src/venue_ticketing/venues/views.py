"""Endpoints for places, rooms, layouts and seats."""

from typing import Any, cast

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.permissions import has_action
from venue_ticketing.accounts.models import User
from venue_ticketing.core.api_errors import guarded, not_found

from . import services
from .models import Layout, Location, Room
from .services import VenueError


def layout_summary(layout: Layout) -> dict[str, Any]:
    """A layout as the Layouts screen needs it.

    Args:
        layout: The layout to describe.

    Returns:
        A dict with the layout's name, state and seat counts.
    """
    return {
        "id": str(layout.pk),
        "name": layout.name,
        "kind": layout.kind,
        "seat_count": layout.seats.count(),
        "out_of_service_count": layout.seats.filter(service_status="out_of_service").count(),
        "accepted": layout.accepted_at is not None,
        "locked": services.is_locked(layout),
        "copied_from": str(layout.copied_from_id) if layout.copied_from_id else None,
        "package_version": layout.package_version,
    }


class VenueTreeView(APIView):
    """Locations, rooms and layouts, plus which levels the screens should show."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Return the whole tree.

        Args:
            request: The incoming DRF request.

        Returns:
            The locations, rooms and layouts the screens need.
        """
        tree = [
            {
                "id": str(location.pk),
                "name": location.name,
                "address": location.address,
                "rooms": [
                    {
                        "id": str(room.pk),
                        "name": room.name,
                        "gap_minutes": room.gap_minutes,
                        "layouts": [layout_summary(x) for x in room.layouts.all()],
                    }
                    for room in location.rooms.all()
                ],
            }
            for location in Location.objects.prefetch_related("rooms__layouts")
        ]
        return Response({"levels": services.levels_to_show(), "locations": tree})


class LocationInput(serializers.Serializer[Any]):
    """A new location."""

    name = serializers.CharField(max_length=200)
    address = serializers.CharField(max_length=300, required=False, allow_blank=True)


class RoomInput(serializers.Serializer[Any]):
    """A new room, or a change to one."""

    location = serializers.PrimaryKeyRelatedField(queryset=Location.objects.all(), required=False)
    name = serializers.CharField(max_length=200, required=False)
    gap_minutes = serializers.IntegerField(min_value=0, max_value=1440, required=False)


class LayoutInput(serializers.Serializer[Any]):
    """A new layout."""

    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
    name = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(choices=[Layout.FIXED, Layout.DYNAMIC], default=Layout.FIXED)


class LocationCreateView(APIView):
    """Add a location."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=LocationInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create a location.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new location.
        """
        data = LocationInput(data=request.data)
        data.is_valid(raise_exception=True)
        if Location.objects.filter(name__iexact=data.validated_data["name"].strip()).exists():
            return Response({"detail": "That name is already used."}, status=400)
        location = Location.objects.create(
            name=data.validated_data["name"].strip(),
            address=data.validated_data.get("address", ""),
        )
        return Response({"id": str(location.pk)}, status=status.HTTP_201_CREATED)


class RoomCreateView(APIView):
    """Add a room."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=RoomInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create a room in a location.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new room.
        """
        data = RoomInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        if "location" not in values or "name" not in values:
            return Response({"detail": "A room needs a location and a name."}, status=400)
        if Room.objects.filter(location=values["location"], name__iexact=values["name"]).exists():
            return Response({"detail": "That room name is already used here."}, status=400)
        room = Room.objects.create(
            location=values["location"],
            name=values["name"].strip(),
            gap_minutes=values.get("gap_minutes", 0),
        )
        return Response({"id": str(room.pk)}, status=status.HTTP_201_CREATED)


class RoomDetailView(APIView):
    """Change a room's name or gap."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=RoomInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, room_id: str) -> Response:
        """Update the room.

        Args:
            request: The incoming DRF request.
            room_id: Primary key of the room, taken from the URL.

        Returns:
            The room after the change.
        """
        room = Room.objects.filter(pk=room_id).first()
        if room is None:
            return not_found()
        data = RoomInput(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        for field in ("name", "gap_minutes"):
            if field in data.validated_data:
                setattr(room, field, data.validated_data[field])
        room.save()
        return Response({"id": str(room.pk), "name": room.name, "gap_minutes": room.gap_minutes})


class LayoutCreateView(APIView):
    """Add a layout to a room."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=LayoutInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create an empty layout. Its seats come from a seat list.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new empty layout.
        """
        data = LayoutInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        if Layout.objects.filter(room=values["room"], name__iexact=values["name"]).exists():
            return Response(
                {"detail": "That layout name is already used in this room."}, status=400
            )
        layout = Layout.objects.create(
            room=values["room"], name=values["name"].strip(), kind=values["kind"]
        )
        return Response(layout_summary(layout), status=status.HTTP_201_CREATED)


class SeatListView(APIView):
    """Save a seat list. A locked layout is copied and the copy changed."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def put(self, request: Request, layout_id: str) -> Response:
        """Apply the seat list; the answer says which layout holds the seats now.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The layout that now holds the seats.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        seat_list = dict(request.data)
        result, error = guarded(
            lambda: services.apply_seat_list(layout, seat_list, cast(User, request.user)),
            (VenueError,),
        )
        return error or Response(layout_summary(cast(Layout, result)))


class AcceptLayoutView(APIView):
    """Accept a prepared layout."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, layout_id: str) -> Response:
        """Mark the layout accepted.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The accepted layout.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        result, error = guarded(
            lambda: services.accept_layout(layout, cast(User, request.user)), (VenueError,)
        )
        return error or Response(layout_summary(cast(Layout, result)))


class CopyLayoutView(APIView):
    """Copy a layout."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=None, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, layout_id: str) -> Response:
        """Copy the layout with all its seats.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            201 with the copy.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        return Response(layout_summary(services.copy_layout(layout)), status=201)


class ServiceInput(serializers.Serializer[Any]):
    """Mark seats out of, or back in, service."""

    layout = serializers.PrimaryKeyRelatedField(queryset=Layout.objects.all())
    seat_keys = serializers.ListField(child=serializers.CharField(), min_length=1)
    in_service = serializers.BooleanField()
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    also_layouts = serializers.PrimaryKeyRelatedField(
        queryset=Layout.objects.all(), many=True, required=False
    )


class SeatServiceView(APIView):
    """Mark seats out of service, or back in service."""

    permission_classes = [has_action("seat.mark_out_of_service")]

    @extend_schema(request=ServiceInput, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request) -> Response:
        """Change the seats' service status.

        Args:
            request: The incoming DRF request.

        Returns:
            A dict with the number of seats changed.
        """
        data = ServiceInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        result, error = guarded(
            lambda: services.set_service_status(
                v["layout"],
                v["seat_keys"],
                v["in_service"],
                v.get("reason", ""),
                cast(User, request.user),
                v.get("also_layouts"),
            ),
            (VenueError,),
        )
        return error or Response({"changed": result})


class PublicLayoutView(APIView):
    """A layout's seats, for the buyer's seat map. Contains nothing private."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, layout_id: str) -> Response:
        """Return sections and seats in seat order.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The layout's sections and seats in seat order.
        """
        layout = Layout.objects.select_related("room__location").filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        return Response(
            {
                "id": str(layout.pk),
                "name": layout.name,
                "room": layout.room.name,
                "location": layout.room.location.name,
                "package_version": layout.package_version,
                "sections": [{"key": s.key, "name": s.name} for s in layout.sections.all()],
                "seats": [
                    {
                        "seat_key": s.seat_key,
                        "section": s.section.key,
                        "row": s.row_label,
                        "number": s.seat_label,
                        "x": s.x,
                        "y": s.y,
                        "z": s.z,
                    }
                    for s in layout.seats.select_related("section")
                ],
            }
        )
