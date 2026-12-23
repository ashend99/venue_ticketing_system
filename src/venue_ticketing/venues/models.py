"""Places, rooms, layouts and seats.

Tenant-facing wording stays generic: "location", "room", "layout", "seat".
"""

from django.db import models

from venue_ticketing.core.models import BaseModel, validate_time_zone


class Location(BaseModel):
    """A place, such as one building."""

    name = models.CharField(max_length=200, unique=True)
    address = models.CharField(max_length=300, blank=True)
    # Blank means "use the tenant's time zone".
    time_zone = models.CharField(max_length=64, blank=True, validators=[validate_time_zone])

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        """Show the location as its name.

        Returns:
            The location's name.
        """
        return self.name


class RoomModel(BaseModel):
    """A 3D room model that has been registered so rooms can use it.

    ``folder`` only says where the files are (inside ``ROOM_MODELS_DIR``); ``name`` is what people
    see and was given at registration.
    """

    name = models.CharField(max_length=100, unique=True)
    folder = models.CharField(max_length=64, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        """Show the model's registered name.

        Returns:
            The name.
        """
        return self.name


class Room(BaseModel):
    """A physical space in a location. Each room has its own name, even if two are identical."""

    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="rooms")
    name = models.CharField(max_length=200)
    # The break needed after one use before the next can start.
    gap_minutes = models.PositiveIntegerField(default=0)
    # The 3D model of this room. It fixes where the seats are; every layout of the room starts
    # with all of them.
    room_model = models.ForeignKey(
        RoomModel, null=True, blank=True, on_delete=models.PROTECT, related_name="rooms"
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["location", "name"], name="room_name_unique_in_place")
        ]

    def __str__(self) -> str:
        """Show the room with its location.

        Returns:
            Location name and room name.
        """
        return f"{self.location} / {self.name}"


class Layout(BaseModel):
    """One seating arrangement of a room, with its own seats."""

    FIXED = "fixed"
    DYNAMIC = "dynamic"
    KINDS = [(FIXED, "Fixed"), (DYNAMIC, "Arranged for each event")]

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="layouts")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=KINDS, default=FIXED)
    # Bumped when the 3D package changes. An occurrence pins the version it was published with.
    package_version = models.PositiveIntegerField(default=1)
    # Set when the tenant has reviewed and accepted the prepared layout.
    accepted_at = models.DateTimeField(null=True, blank=True)
    copied_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies"
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["room", "name"], name="layout_name_unique_in_room")
        ]

    def __str__(self) -> str:
        """Show the layout with its room.

        Returns:
            Room name and layout name.
        """
        return f"{self.room.name} / {self.name}"


class Section(BaseModel):
    """A named group of seats, such as "Balcony". Prices are assigned per section."""

    layout = models.ForeignKey(Layout, on_delete=models.CASCADE, related_name="sections")
    key = models.CharField(max_length=64)
    name = models.CharField(max_length=100)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["layout", "key"], name="section_key_unique_in_layout")
        ]

    def __str__(self) -> str:
        """Show the section as its name.

        Returns:
            The section's name.
        """
        return self.name


class Seat(BaseModel):
    """One seat of a layout.

    ``seat_key`` comes from the venue package, is unique within the layout, is assigned once and
    never reused. The backend never parses it.
    """

    IN_SERVICE = "in_service"
    OUT_OF_SERVICE = "out_of_service"
    SERVICE_STATUSES = [(IN_SERVICE, "In service"), (OUT_OF_SERVICE, "Out of service")]

    layout = models.ForeignKey(Layout, on_delete=models.CASCADE, related_name="seats")
    seat_key = models.CharField(max_length=64)
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="seats")
    row_label = models.CharField(max_length=20, blank=True)
    seat_label = models.CharField(max_length=20, blank=True)
    # The seat's place in the layout's seat list. The availability string follows this order.
    sort_order = models.PositiveIntegerField(default=0)
    # Left out of this layout: not shown to buyers and never sold. Different from a broken seat,
    # which stays on the map as unavailable.
    excluded = models.BooleanField(default=False)
    x = models.FloatField(null=True, blank=True)
    y = models.FloatField(null=True, blank=True)
    z = models.FloatField(null=True, blank=True)
    service_status = models.CharField(
        max_length=16, choices=SERVICE_STATUSES, default=IN_SERVICE, db_index=True
    )
    service_reason = models.CharField(max_length=200, blank=True)
    service_changed_at = models.DateTimeField(null=True, blank=True)
    service_changed_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["sort_order", "seat_key"]
        constraints = [
            models.UniqueConstraint(fields=["layout", "seat_key"], name="seat_key_unique_in_layout")
        ]

    def __str__(self) -> str:
        """Show the seat as its key.

        Returns:
            The seat key.
        """
        return self.seat_key
