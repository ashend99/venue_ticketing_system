"""Endpoints for places, rooms, layouts and seats."""

from typing import Any, cast
from uuid import UUID

from django.http import FileResponse, Http404, HttpRequest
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

from . import model_files, services
from .models import Layout, Location, Room, RoomModel, Seat
from .services import VenueError


def seat_data(seat: Seat) -> dict[str, Any]:
    """A seat as the seat maps need it.

    Args:
        seat: The seat, with its section loaded.

    Returns:
        The seat's key, place in the room and section.
    """
    return {
        "seat_key": seat.seat_key,
        "section": seat.section.key,
        "row": seat.row_label,
        "number": seat.seat_label,
        "x": seat.x,
        "y": seat.y,
        "z": seat.z,
    }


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
        "used_seat_count": layout.seats.filter(excluded=False).count(),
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
                        "model": str(room.room_model_id or ""),
                        "layouts": [layout_summary(x) for x in room.layouts.all()],
                    }
                    for room in location.rooms.all()
                ],
            }
            for location in Location.objects.prefetch_related("rooms__layouts__room")
        ]
        models = [
            {"key": str(m.pk), "name": m.name, "folder": m.folder} for m in RoomModel.objects.all()
        ]
        return Response({"levels": services.levels_to_show(), "locations": tree, "models": models})


class LocationInput(serializers.Serializer[Any]):
    """A new location."""

    name = serializers.CharField(max_length=200)
    address = serializers.CharField(max_length=300, required=False, allow_blank=True)


class RoomInput(serializers.Serializer[Any]):
    """A new room, or a change to one."""

    # Left out, the room goes into the one default place (screens no longer ask about places).
    location = serializers.PrimaryKeyRelatedField(queryset=Location.objects.all(), required=False)
    name = serializers.CharField(max_length=200, required=False)
    gap_minutes = serializers.IntegerField(min_value=0, max_value=1440, required=False)
    model = serializers.CharField(max_length=40, required=False, allow_blank=True)


class LayoutInput(serializers.Serializer[Any]):
    """A new layout."""

    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
    name = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(choices=[Layout.FIXED, Layout.DYNAMIC], default=Layout.FIXED)


class LayoutChangeInput(serializers.Serializer[Any]):
    """A layout's new name."""

    name = serializers.CharField(max_length=200)


class UnusedSeatsInput(serializers.Serializer[Any]):
    """The seats a layout leaves out."""

    seat_keys = serializers.ListField(child=serializers.CharField(max_length=64), allow_empty=True)


def pick_model(key: str) -> RoomModel | None:
    """The registered model a room form chose.

    Args:
        key: The model's ID, or an empty string for none.

    Returns:
        The model, or None for none.

    Raises:
        VenueError: When there is no such registered model.
    """
    if not key:
        return None
    try:
        return RoomModel.objects.get(pk=UUID(key))
    except (ValueError, RoomModel.DoesNotExist) as error:
        raise VenueError("Register that model before using it.") from error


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
        if "name" not in values:
            return Response({"detail": "A room needs a name."}, status=400)
        if "location" not in values:
            values["location"] = Location.objects.order_by(
                "created_at"
            ).first() or Location.objects.create(name="Main")
        if Room.objects.filter(location=values["location"], name__iexact=values["name"]).exists():
            return Response({"detail": "That room name is already used here."}, status=400)
        room_model, error = guarded(lambda: pick_model(values.get("model", "")), (VenueError,))
        if error:
            return error
        room = Room.objects.create(
            location=values["location"],
            name=values["name"].strip(),
            gap_minutes=values.get("gap_minutes", 0),
            room_model=room_model,
        )
        return Response({"id": str(room.pk)}, status=status.HTTP_201_CREATED)


class RoomDetailView(APIView):
    """Change a room's name, gap or 3D model, or delete it."""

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
        room_model, error = guarded(
            lambda: pick_model(data.validated_data.get("model", "")), (VenueError,)
        )
        if error:
            return error
        model = data.validated_data.get("model")
        if model is not None and model != str(room.room_model_id or "") and room.layouts.exists():
            return Response(
                {"detail": "Delete this room's layouts before changing its model."}, status=400
            )
        name = data.validated_data.get("name")
        if name is not None:
            others = Room.objects.filter(location=room.location, name__iexact=name)
            if others.exclude(pk=room.pk).exists():
                return Response({"detail": "That room name is already used here."}, status=400)
        for field in ("name", "gap_minutes"):
            if field in data.validated_data:
                setattr(room, field, data.validated_data[field])
        if "model" in data.validated_data:
            room.room_model = room_model
        room.save()
        return Response(
            {
                "id": str(room.pk),
                "name": room.name,
                "gap_minutes": room.gap_minutes,
                "model": str(room.room_model_id or ""),
            }
        )

    @extend_schema(responses={204: None})
    def delete(self, request: Request, room_id: str) -> Response:
        """Delete the room when nothing uses it.

        Args:
            request: The incoming DRF request.
            room_id: Primary key of the room, taken from the URL.

        Returns:
            An empty 204 response, or 400 saying why it cannot be deleted.
        """
        room = Room.objects.select_related("location").filter(pk=room_id).first()
        if room is None:
            return not_found()
        _, error = guarded(
            lambda: services.delete_room(room, cast(User, request.user)), (VenueError,)
        )
        return error or Response(status=status.HTTP_204_NO_CONTENT)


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
        layout, error = guarded(
            lambda: services.create_layout(
                values["room"], values["name"], values["kind"], cast(User, request.user)
            ),
            (VenueError,),
        )
        return error or Response(
            layout_summary(cast(Layout, layout)), status=status.HTTP_201_CREATED
        )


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


class LayoutDetailView(APIView):
    """Look at a layout with all its seats, rename it, or delete it."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, layout_id: str) -> Response:
        """Return every seat, including those the layout leaves out.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The layout's sections and seats in seat order.
        """
        layout = Layout.objects.select_related("room__room_model").filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        return Response(
            {
                "id": str(layout.pk),
                "name": layout.name,
                "model": model_info(layout.room.room_model),
                "sections": [{"key": s.key, "name": s.name} for s in layout.sections.all()],
                "seats": [
                    {
                        **seat_data(seat),
                        "used": not seat.excluded,
                        "out_of_service": seat.service_status == "out_of_service",
                    }
                    for seat in layout.seats.select_related("section")
                ],
            }
        )

    @extend_schema(request=LayoutChangeInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, layout_id: str) -> Response:
        """Rename the layout. The seats do not change, so a locked layout is not copied.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The layout after the change.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        data = LayoutChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        name = data.validated_data["name"].strip()
        others = Layout.objects.filter(room=layout.room, name__iexact=name).exclude(pk=layout.pk)
        if others.exists():
            return Response(
                {"detail": "That layout name is already used in this room."}, status=400
            )
        layout.name = name
        layout.save(update_fields=["name", "updated_at"])
        return Response(layout_summary(layout))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, layout_id: str) -> Response:
        """Delete the layout when nothing uses it.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            An empty 204 response, or 400 saying why it cannot be deleted.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        _, error = guarded(
            lambda: services.delete_layout(layout, cast(User, request.user)), (VenueError,)
        )
        return error or Response(status=status.HTTP_204_NO_CONTENT)


class UnusedSeatsView(APIView):
    """Choose which seats a layout leaves out."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=UnusedSeatsInput, responses=OpenApiTypes.OBJECT)
    def put(self, request: Request, layout_id: str) -> Response:
        """Replace the list of left-out seats; the answer says which layout holds it now.

        Args:
            request: The incoming DRF request.
            layout_id: Primary key of the layout, taken from the URL.

        Returns:
            The layout that now holds the change.
        """
        layout = Layout.objects.filter(pk=layout_id).first()
        if layout is None:
            return not_found()
        data = UnusedSeatsInput(data=request.data)
        data.is_valid(raise_exception=True)
        result, error = guarded(
            lambda: services.set_unused_seats(
                layout, data.validated_data["seat_keys"], cast(User, request.user)
            ),
            (VenueError,),
        )
        return error or Response(layout_summary(cast(Layout, result)))


def model_info(model: RoomModel | None) -> dict[str, Any] | None:
    """What a 3D viewer needs to show a room's model.

    Args:
        model: The registered model, or None.

    Returns:
        The file's address and camera view, or None when there is no model or its files are gone.
    """
    if model is None:
        return None
    try:
        view = model_files.read_folder(model.folder)["view"]
    except model_files.ModelFileError:
        return None
    return {"url": model_files.model_url(model.folder), "view": view}


def preview_data(folder: str) -> dict[str, Any]:
    """A model folder's seats in the shape the seat maps use.

    Args:
        folder: The folder's name.

    Returns:
        The sections, seats and model information.

    Raises:
        ModelFileError: When the folder cannot be used.
    """
    data = model_files.read_folder(folder)
    return {
        "model": {"url": model_files.model_url(folder), "view": data["view"]},
        "sections": data["sections"],
        "seats": data["seats"],
    }


class ModelInput(serializers.Serializer[Any]):
    """A model to register."""

    name = serializers.CharField(max_length=100)
    folder = serializers.CharField(max_length=64)


class ModelNameInput(serializers.Serializer[Any]):
    """A registered model's new name."""

    name = serializers.CharField(max_length=100)


def model_summary(model: RoomModel) -> dict[str, Any]:
    """A registered model as the Models page lists it.

    Args:
        model: The registered model.

    Returns:
        Its name, folder and room count, and its seat count (None when the files cannot be read).
    """
    try:
        seat_count = len(model_files.read_folder(model.folder)["seats"])
    except model_files.ModelFileError:
        seat_count = None
    return {
        "id": str(model.pk),
        "name": model.name,
        "folder": model.folder,
        "seat_count": seat_count,
        "room_count": model.rooms.count(),
    }


class ModelListView(APIView):
    """Registered models, and the folders that are waiting to be registered."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(operation_id="admin_models_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """List the models.

        Args:
            request: The incoming DRF request.

        Returns:
            The registered models and the unregistered folder names.
        """
        registered = list(RoomModel.objects.all())
        taken = {model.folder for model in registered}
        return Response(
            {
                "registered": [model_summary(model) for model in registered],
                "unregistered": [f for f in model_files.list_folders() if f not in taken],
            }
        )

    @extend_schema(request=ModelInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Register a folder under a name.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new model, or 400 saying what is wrong.
        """
        data = ModelInput(data=request.data)
        data.is_valid(raise_exception=True)
        model, error = guarded(
            lambda: services.register_model(
                data.validated_data["name"],
                data.validated_data["folder"],
                cast(User, request.user),
            ),
            (VenueError,),
        )
        return error or Response(
            model_summary(cast(RoomModel, model)), status=status.HTTP_201_CREATED
        )


class ModelDetailView(APIView):
    """Rename a registered model, or take it off the register."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(request=ModelNameInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, model_id: str) -> Response:
        """Rename the model.

        Args:
            request: The incoming DRF request.
            model_id: Primary key of the model, taken from the URL.

        Returns:
            The model after the change.
        """
        model = RoomModel.objects.filter(pk=model_id).first()
        if model is None:
            return not_found()
        data = ModelNameInput(data=request.data)
        data.is_valid(raise_exception=True)
        _, error = guarded(
            lambda: services.rename_model(
                model, data.validated_data["name"], cast(User, request.user)
            ),
            (VenueError,),
        )
        return error or Response(model_summary(model))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, model_id: str) -> Response:
        """Remove the model when no room uses it.

        Args:
            request: The incoming DRF request.
            model_id: Primary key of the model, taken from the URL.

        Returns:
            An empty 204 response, or 400 saying why it cannot be removed.
        """
        model = RoomModel.objects.filter(pk=model_id).first()
        if model is None:
            return not_found()
        _, error = guarded(
            lambda: services.remove_model(model, cast(User, request.user)), (VenueError,)
        )
        return error or Response(status=status.HTTP_204_NO_CONTENT)


class ModelPreviewView(APIView):
    """The seats of a model folder, registered or not."""

    permission_classes = [has_action("layout.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, folder: str) -> Response:
        """Return the folder's sections and seats.

        Args:
            request: The incoming DRF request.
            folder: The folder name, taken from the URL.

        Returns:
            The sections, seats and model information.
        """
        data, error = guarded(lambda: preview_data(folder), (model_files.ModelFileError,))
        return error or Response(data)


def model_file(request: HttpRequest, folder: str) -> FileResponse:
    """Send a model's 3D file. Models are pictures of rooms, so anyone may load them.

    A plain Django view: the file is binary and needs none of the API's parsing or throttling.

    Args:
        request: The incoming request.
        folder: The folder name, taken from the URL.

    Returns:
        The GLB file.

    Raises:
        Http404: When there is no such model.
    """
    try:
        path = model_files.folder_path(folder) / model_files.GLB_NAME
    except model_files.ModelFileError as error:
        raise Http404 from error
    response = FileResponse(path.open("rb"), content_type="model/gltf-binary")
    response["Cache-Control"] = "public, max-age=3600"
    return response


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
        layout = (
            Layout.objects.select_related("room__location", "room__room_model")
            .filter(pk=layout_id)
            .first()
        )
        if layout is None:
            return not_found()
        return Response(
            {
                "id": str(layout.pk),
                "name": layout.name,
                "room": layout.room.name,
                "location": layout.room.location.name,
                "package_version": layout.package_version,
                "model": model_info(layout.room.room_model),
                "sections": [{"key": s.key, "name": s.name} for s in layout.sections.all()],
                "seats": [
                    seat_data(seat)
                    for seat in layout.seats.filter(excluded=False).select_related("section")
                ],
            }
        )
