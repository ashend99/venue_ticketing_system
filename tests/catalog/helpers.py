"""Builders shared by catalogue tests."""

from datetime import UTC, datetime, timedelta
from typing import Any

from venue_ticketing.catalog import services
from venue_ticketing.catalog.models import Event, Occurrence, PriceTier
from venue_ticketing.venues.models import Layout, Location, Room
from venue_ticketing.venues.services import accept_layout, apply_seat_list

NOW = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
START = datetime(2030, 2, 1, 18, 0, tzinfo=UTC)


def seat_list(rows: int = 2, per_row: int = 3) -> dict[str, Any]:
    """A small seat list: section A is row 1, section B is the rest."""
    seats = []
    for r in range(rows):
        for n in range(per_row):
            seats.append(
                {
                    "seat_key": f"{chr(65 + r)}{n + 1}",
                    "section": "A" if r == 0 else "B",
                    "row": chr(65 + r),
                    "number": str(n + 1),
                }
            )
    return {
        "sections": [{"key": "A", "name": "Front"}, {"key": "B", "name": "Back"}],
        "seats": seats,
    }


def make_room(name: str = "Hall 1", gap_minutes: int = 0) -> Room:
    """A room in the main building."""
    location = Location.objects.get_or_create(name="Main building")[0]
    room = Room.objects.get_or_create(location=location, name=name)[0]
    if room.gap_minutes != gap_minutes:
        room.gap_minutes = gap_minutes
        room.save()
    return room


def make_layout(name: str = "Concert", room: Room | None = None, accept: bool = True) -> Layout:
    """A layout with six seats in two sections, in the given room (default: Hall 1)."""
    layout = Layout.objects.create(room=room or make_room(), name=name)
    apply_seat_list(layout, seat_list())
    if accept:
        accept_layout(layout)
    return layout


def make_event(
    layout: Layout, name: str = "Show", price_front: int = 5000, price_back: int = 3000
) -> Event:
    """An event with two priced tiers assigned to the layout's two sections."""
    event = services.create_event(None, name, layout=layout, use_templates=False)
    front = services.add_tier(None, event, "Front price", price_front)
    back = services.add_tier(None, event, "Back price", price_back)
    services.assign_sections(None, event, layout, {"A": front, "B": back})
    return event


def make_occurrence(
    event: Event,
    start: datetime = START,
    hours: int = 2,
    layout: Layout | None = None,
    **kwargs: Any,
) -> Occurrence:
    """A draft occurrence that opens sales a week before and closes at the start."""
    if event.schedule_mode == Event.SINGLE and event.occurrences.exists():
        services.set_schedule_mode(event, Event.MULTIPLE)
    opens = kwargs.pop("public_sales_open_at", start - timedelta(days=7))
    return services.create_occurrence(
        None,
        event,
        start,
        start + timedelta(hours=hours),
        layout=layout,
        public_sales_open_at=opens,
        **kwargs,
    )


def publish(event: Event, start: datetime = START, hours: int = 2) -> Occurrence:
    """A published occurrence (publishing is checked against NOW, long before the start)."""
    return services.publish_occurrence(make_occurrence(event, start, hours), now=NOW)


def tier(event: Event, name: str) -> PriceTier:
    """Look up an event's tier by name."""
    return PriceTier.objects.get(event=event, name=name)
