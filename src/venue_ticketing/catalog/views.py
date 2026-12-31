"""Endpoints for events, prices and occurrences."""

import re
from datetime import datetime, time
from typing import Any, cast

from django.db import transaction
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
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.venues.models import Layout

from . import services
from .models import Event, Occurrence, PriceTier
from .services import CatalogError

# A YouTube video link in any of its usual forms, with the video's 11-character id.
YOUTUBE_VIDEO = re.compile(
    r"^https://(www\.|m\.)?(youtube\.com/(watch\?(.*&)?v=|shorts/|embed/)|youtu\.be/)"
    r"[A-Za-z0-9_-]{11}([?&#/].*)?$"
)


def _tier(tier: PriceTier, settings: TenantSettings) -> dict[str, Any]:
    """Describe a price tier for the screens.

    Args:
        tier: The price tier to describe.
        settings: Tenant settings, used to format money.

    Returns:
        A dict with the tier's ID, name, amount and display amount.
    """
    return {
        "id": str(tier.pk),
        "name": tier.name,
        "amount_minor": tier.amount_minor,
        # Every price comes with its display form, so no screen formats money itself.
        "amount_display": settings.format_amount(tier.amount_minor),
    }


def occurrence_data(occurrence: Occurrence, staff: bool = False) -> dict[str, Any]:
    """An occurrence with its sale status.

    Args:
        occurrence: The showing (occurrence) concerned.
        staff: True for the staff view, which also shows drafts and internal details.

    Returns:
        A dict with the showing's times, room, status and sale status; staff also get problems
        and clashes.
    """
    data: dict[str, Any] = {
        "id": str(occurrence.pk),
        "room": occurrence.room.name,
        "location": occurrence.room.location.name,
        "layout_id": str(occurrence.layout_id),
        "starts_at": occurrence.starts_at,
        "ends_at": occurrence.ends_at,
        "public_sales_open_at": occurrence.public_sales_open_at,
        "sales_close_at": occurrence.sales_close_at,
        "sale_status": services.sale_status(occurrence, staff=staff),
    }
    if occurrence.status == Occurrence.POSTPONED:
        # Buyers see why sales stopped, and the new date once there is one.
        plan = occurrence.postponements.first()
        data["postponement"] = {
            "new_starts_at": plan.new_starts_at if plan else None,
            "message": plan.message if plan else "",
        }
    if staff:
        data["status"] = occurrence.status
        data["staff_sales_open_at"] = occurrence.staff_sales_open_at
        data["problems"] = [
            {"code": p.code, "message": p.message}
            for p in services.publish_problems(occurrence)
            if occurrence.status == Occurrence.DRAFT
        ]
        data["clashes"] = [str(o.pk) for o in services.overlap_warnings(occurrence)]
    return data


def _section_prices(event: Event) -> dict[str, list[str]]:
    """The price options of each section, as ``layout:section key`` to a list of price IDs.

    Args:
        event: The event concerned.

    Returns:
        For each section the IDs of the prices it offers, default first.
    """
    result: dict[str, list[str]] = {}
    for st in event.section_tiers.select_related("section"):
        key = f"{st.section.layout_id}:{st.section.key}"
        result.setdefault(key, []).append(str(st.tier_id))
    return result


def event_data(event: Event, staff: bool = False) -> dict[str, Any]:
    """An event with its tiers and dates. Buyers only see published dates.

    Args:
        event: The event concerned.
        staff: True for the staff view, which also shows drafts and internal details.

    Returns:
        A dict with the event, its tiers and its showings.
    """
    settings = TenantSettings.load()
    visible = (
        event.occurrences.all()
        if staff
        else event.occurrences.filter(
            status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED, Occurrence.POSTPONED]
        )
    )
    occurrences = visible.select_related("room__location")
    return {
        "id": str(event.pk),
        "name": event.name,
        "description": event.description,
        "image_url": event.image_url,
        "promo_youtube_url": event.promo_youtube_url,
        "promo_video_url": event.promo_video_url,
        "sales_open_at": event.sales_open_at,
        "removed_at": event.removed_at,
        "default_layout_id": str(event.default_layout_id) if event.default_layout_id else None,
        "tiers": [_tier(t, settings) for t in event.tiers.all()],
        "section_prices": _section_prices(event),
        "occurrences": [occurrence_data(o, staff) for o in occurrences],
    }


# ---- public ---------------------------------------------------------------------------------


class PublicEventListView(APIView):
    """Events buyers can see."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(operation_id="events_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Events with at least one published date.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of events buyers can see.
        """
        return Response([event_data(e) for e in services.visible_events()])


class PublicEventDetailView(APIView):
    """One event, as buyers see it."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, event_id: str) -> Response:
        """The event, or 404 when it has no published date.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The event, or 404.
        """
        event = services.visible_events().filter(pk=event_id).first()
        return Response(event_data(event)) if event else not_found()


# ---- staff ----------------------------------------------------------------------------------


class EventInput(serializers.Serializer[Any]):
    """Create or change an event."""

    name = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    image_url = serializers.URLField(required=False, allow_blank=True)
    promo_youtube_url = serializers.URLField(required=False, allow_blank=True)
    promo_video_url = serializers.URLField(required=False, allow_blank=True, max_length=500)
    layout = serializers.PrimaryKeyRelatedField(queryset=Layout.objects.all(), required=False)
    sales_open_at = serializers.DateTimeField(required=False)

    def validate_promo_youtube_url(self, value: str) -> str:
        """Accept only links that name one YouTube video.

        Args:
            value: The link that was typed, possibly empty.

        Returns:
            The link unchanged.

        Raises:
            serializers.ValidationError: When it is not a link to a YouTube video.
        """
        if value and not YOUTUBE_VIDEO.match(value):
            raise serializers.ValidationError("Enter the link of one YouTube video.")
        return value

    def validate_promo_video_url(self, value: str) -> str:
        """Require a secure address: browsers block plain http files on a secure page.

        Args:
            value: The link that was typed, possibly empty.

        Returns:
            The link unchanged.

        Raises:
            serializers.ValidationError: When it does not start with https.
        """
        if value and not value.startswith("https://"):
            raise serializers.ValidationError("The link must start with https://.")
        return value


class EventListView(APIView):
    """List events and create new ones."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(operation_id="admin_events_list", responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """Every event, drafts included. ``?removed=1`` lists the removed ones instead.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of every event.
        """
        removed = request.query_params.get("removed") == "1"
        events = Event.objects.filter(removed_at__isnull=not removed)
        return Response([event_data(e, staff=True) for e in events])

    @extend_schema(request=EventInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Create an event, with prices copied from the templates.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new event.
        """
        data = EventInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = dict(data.validated_data)
        name = v.pop("name", "")
        layout = v.pop("layout", None)
        event, error = guarded(
            lambda: services.create_event(cast(User, request.user), name, layout=layout, **v),
            (CatalogError,),
        )
        return error or Response(event_data(cast(Event, event), True), status=201)


class EventDetailView(APIView):
    """Read or change one event."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request, event_id: str) -> Response:
        """The event with all its dates.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The event with all its showings.
        """
        event = Event.objects.filter(pk=event_id).first()
        return Response(event_data(event, True)) if event else not_found()

    @extend_schema(request=EventInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, event_id: str) -> Response:
        """Change the description, image, sales rule or single/multiple setting.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The event after the change.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        data = EventInput(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        v = data.validated_data

        @transaction.atomic
        def change() -> Event:
            """Apply the requested changes to the event inside one transaction.

            Returns:
                The changed event.
            """
            editable = ("name", "description", "image_url", "promo_youtube_url", "promo_video_url")
            for field in editable:
                if field in v:
                    setattr(event, field, v[field])
            event.save()
            if "sales_open_at" in v:
                services.set_sales_opening(cast(User, request.user), event, v["sales_open_at"])
            return event

        result, error = guarded(change, (CatalogError,))
        return error or Response(event_data(cast(Event, result), True))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, event_id: str) -> Response:
        """Delete the event when none of its dates was ever published.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            An empty 204 response, or 400 saying why it cannot be deleted.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        _, error = guarded(
            lambda: services.delete_event(event, cast(User, request.user)), (CatalogError,)
        )
        return error or Response(status=status.HTTP_204_NO_CONTENT)


class TierInput(serializers.Serializer[Any]):
    """A price tier."""

    name = serializers.CharField(max_length=100)
    amount_minor = serializers.IntegerField(min_value=0)


class TierCreateView(APIView):
    """Add a tier to an event."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=TierInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, event_id: str) -> Response:
        """Create the tier.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            201 with the new tier.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        data = TierInput(data=request.data)
        data.is_valid(raise_exception=True)
        tier, error = guarded(
            lambda: services.add_tier(
                cast(User, request.user),
                event,
                data.validated_data["name"],
                data.validated_data["amount_minor"],
            ),
            (CatalogError,),
        )
        return error or Response(_tier(cast(PriceTier, tier), TenantSettings.load()), status=201)


class TierDetailView(APIView):
    """Change a tier's price."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=TierInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, tier_id: str) -> Response:
        """New seats use the new price; existing seats keep theirs.

        Args:
            request: The incoming DRF request.
            tier_id: Primary key of the price tier, taken from the URL.

        Returns:
            The tier with its new price.
        """
        tier = PriceTier.objects.filter(pk=tier_id).first()
        if tier is None:
            return not_found()
        data = TierInput(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        result, error = guarded(
            lambda: services.change_tier_price(
                cast(User, request.user), tier, data.validated_data["amount_minor"]
            ),
            (CatalogError,),
        )
        return error or Response(_tier(cast(PriceTier, result), TenantSettings.load()))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, tier_id: str) -> Response:
        """Delete a template or an unused event price.

        Args:
            request: The incoming DRF request.
            tier_id: Primary key of the price tier, taken from the URL.

        Returns:
            204, or 400 with the reason when the price is in use.
        """
        tier = PriceTier.objects.filter(pk=tier_id).first()
        if tier is None:
            return not_found()
        _, error = guarded(
            lambda: services.delete_tier(cast(User, request.user), tier), (CatalogError,)
        )
        return error or Response(status=204)


class PriceTemplateView(APIView):
    """The tiers that new events start from."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request: Request) -> Response:
        """List the templates.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of price template tiers.
        """
        settings = TenantSettings.load()
        return Response([_tier(t, settings) for t in PriceTier.objects.filter(event__isnull=True)])

    @extend_schema(request=TierInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request) -> Response:
        """Add a template tier.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new template tier.
        """
        data = TierInput(data=request.data)
        data.is_valid(raise_exception=True)
        tier, error = guarded(
            lambda: services.add_tier(
                cast(User, request.user),
                None,
                data.validated_data["name"],
                data.validated_data["amount_minor"],
            ),
            (CatalogError,),
        )
        return error or Response(_tier(cast(PriceTier, tier), TenantSettings.load()), status=201)


class SectionPriceInput(serializers.Serializer[Any]):
    """Which tier each section of a layout uses."""

    layout = serializers.PrimaryKeyRelatedField(queryset=Layout.objects.all())
    # Section key to the IDs of the prices it offers; the first is the default.
    assignments = serializers.DictField(
        child=serializers.ListField(child=serializers.UUIDField(), min_length=1)
    )


class SectionPriceView(APIView):
    """Assign sections of a layout to the event's tiers."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=SectionPriceInput, responses=OpenApiTypes.OBJECT)
    def put(self, request: Request, event_id: str) -> Response:
        """Save the assignments.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The event with its saved assignments.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        data = SectionPriceInput(data=request.data)
        data.is_valid(raise_exception=True)
        tiers = {str(t.pk): t for t in event.tiers.all()}
        unknown = [
            str(v)
            for ids in data.validated_data["assignments"].values()
            for v in ids
            if str(v) not in tiers
        ]
        if unknown:
            return Response(
                {"detail": "A section can only use the event's own prices."}, status=400
            )
        _, error = guarded(
            lambda: services.assign_sections(
                cast(User, request.user),
                event,
                data.validated_data["layout"],
                {
                    key: [tiers[str(v)] for v in ids]
                    for key, ids in data.validated_data["assignments"].items()
                },
            ),
            (CatalogError,),
        )
        return error or Response(event_data(event, True))


class OccurrenceInput(serializers.Serializer[Any]):
    """A date and time."""

    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    layout = serializers.PrimaryKeyRelatedField(queryset=Layout.objects.all(), required=False)
    public_sales_open_at = serializers.DateTimeField(required=False)
    sales_close_at = serializers.DateTimeField(required=False)
    staff_sales_open_at = serializers.DateTimeField(required=False, allow_null=True)


class OccurrenceCreateView(APIView):
    """Add one date and time to an event."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=OccurrenceInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, event_id: str) -> Response:
        """Create a draft.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            201 with the new draft showing.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        data = OccurrenceInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = dict(data.validated_data)
        occurrence, error = guarded(
            lambda: services.create_occurrence(
                cast(User, request.user), event, v.pop("starts_at"), v.pop("ends_at"), **v
            ),
            (CatalogError,),
        )
        return error or Response(occurrence_data(cast(Occurrence, occurrence), True), status=201)


class BulkInput(serializers.Serializer[Any]):
    """Several drafts at once: every day at every start time."""

    days = serializers.ListField(child=serializers.DateField(), min_length=1, max_length=366)
    start_times = serializers.ListField(child=serializers.TimeField(), min_length=1, max_length=24)
    duration_minutes = serializers.IntegerField(min_value=1, max_value=1440)
    layout = serializers.PrimaryKeyRelatedField(queryset=Layout.objects.all(), required=False)


class BulkScheduleView(APIView):
    """Create drafts in bulk."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=BulkInput, responses={201: OpenApiTypes.OBJECT})
    def post(self, request: Request, event_id: str) -> Response:
        """Create the drafts.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            201 with the drafts created.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        data = BulkInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        made, error = guarded(
            lambda: services.bulk_schedule(
                cast(User, request.user),
                event,
                v["days"],
                cast(list[time], v["start_times"]),
                v["duration_minutes"],
                v.get("layout"),
            ),
            (CatalogError,),
        )
        return error or Response({"created": len(cast(list[Occurrence], made))}, status=201)


class PublishAllView(APIView):
    """Publish every draft date of an event."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, event_id: str) -> Response:
        """Publish each draft; the answer counts the successes and names the failures.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The number published and a map of failure messages by date ID.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        drafts = event.occurrences.filter(status=Occurrence.DRAFT).values_list("pk", flat=True)
        return Response(services.publish_many(drafts, cast(User, request.user)))


class DraftsView(APIView):
    """Clear the draft dates of an event."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def delete(self, request: Request, event_id: str) -> Response:
        """Delete every draft date; published dates stay.

        Args:
            request: The incoming DRF request.
            event_id: Primary key of the event, taken from the URL.

        Returns:
            The number deleted and the number that had to be kept.
        """
        event = Event.objects.filter(pk=event_id).first()
        if event is None:
            return not_found()
        deleted, kept = services.delete_drafts(event, cast(User, request.user))
        return Response({"deleted": deleted, "kept": kept})


class OccurrenceChangeInput(serializers.Serializer[Any]):
    """A new time for a date."""

    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class OccurrenceDetailView(APIView):
    """Change or delete one date."""

    permission_classes = [has_action("event.manage")]

    @extend_schema(request=OccurrenceChangeInput, responses=OpenApiTypes.OBJECT)
    def patch(self, request: Request, occurrence_id: str) -> Response:
        """Move the date. It keeps its ID.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            The showing at its new time.
        """
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            return not_found()
        data = OccurrenceChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        result, error = guarded(
            lambda: services.reschedule_occurrence(
                occurrence,
                cast(datetime, data.validated_data["starts_at"]),
                cast(datetime, data.validated_data["ends_at"]),
                cast(User, request.user),
            ),
            (CatalogError,),
        )
        return error or Response(occurrence_data(cast(Occurrence, result), True))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, occurrence_id: str) -> Response:
        """Delete a draft.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            An empty 204 response.
        """
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            return not_found()
        _, error = guarded(
            lambda: services.delete_occurrence(occurrence, cast(User, request.user)),
            (CatalogError,),
        )
        return error or Response(status=status.HTTP_204_NO_CONTENT)


class _OccurrenceAction(APIView):
    """Shared handling for publish, unpublish, pause and resume."""

    permission_classes = [has_action("event.manage")]

    def run(self, occurrence: Occurrence, user: User) -> Occurrence:
        """Do the action. Overridden by each view.

        Args:
            occurrence: The showing to act on.
            user: The staff user doing the action.

        Returns:
            The showing after the action.
        """
        raise NotImplementedError  # pragma: no cover - each view supplies its own

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request: Request, occurrence_id: str) -> Response:
        """Find the date and run the action.

        Args:
            request: The incoming DRF request.
            occurrence_id: Primary key of the showing (occurrence), taken from the URL.

        Returns:
            The showing after the action.
        """
        occurrence = Occurrence.objects.filter(pk=occurrence_id).first()
        if occurrence is None:
            return not_found()
        result, error = guarded(
            lambda: self.run(occurrence, cast(User, request.user)), (CatalogError,)
        )
        return error or Response(occurrence_data(cast(Occurrence, result), True))


class PublishView(_OccurrenceAction):
    """Publish a date."""

    def run(self, occurrence: Occurrence, user: User) -> Occurrence:
        """Publish it.

        Args:
            occurrence: The showing to publish.
            user: The staff user doing the action.

        Returns:
            The published showing.
        """
        return services.publish_occurrence(occurrence, user)


class UnpublishView(_OccurrenceAction):
    """Return a date to draft."""

    def run(self, occurrence: Occurrence, user: User) -> Occurrence:
        """Unpublish it.

        Args:
            occurrence: The showing to unpublish.
            user: The staff user doing the action.

        Returns:
            The showing, back as a draft.
        """
        return services.unpublish_occurrence(occurrence, user)


class PauseView(_OccurrenceAction):
    """Pause sales."""

    def run(self, occurrence: Occurrence, user: User) -> Occurrence:
        """Pause it.

        Args:
            occurrence: The showing to pause.
            user: The staff user doing the action.

        Returns:
            The paused showing.
        """
        return services.set_paused(occurrence, True, user)


class ResumeView(_OccurrenceAction):
    """Resume sales."""

    def run(self, occurrence: Occurrence, user: User) -> Occurrence:
        """Resume it.

        Args:
            occurrence: The showing to resume.
            user: The staff user doing the action.

        Returns:
            The showing with sales resumed.
        """
        return services.set_paused(occurrence, False, user)
