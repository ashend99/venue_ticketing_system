"""Unit tests for events, prices, occurrences and publishing."""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.db import connection
from django.db.models import ProtectedError
from django.utils import timezone

from tests.accounts.factories import make_user
from tests.catalog.helpers import (
    NOW,
    START,
    make_event,
    make_layout,
    make_occurrence,
    make_room,
    publish,
    tier,
)
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.catalog import services
from venue_ticketing.catalog.models import (
    Occurrence,
    OccurrencePrice,
    OccurrenceSeat,
    PriceTier,
)
from venue_ticketing.catalog.services import CatalogError, Problem
from venue_ticketing.venues.services import set_service_status

pytestmark = pytest.mark.django_db

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


# ---- events and prices --------------------------------------------------------------------


def test_new_events_copy_the_price_templates() -> None:
    services.add_tier(None, None, "Standard", 4000, 1)
    services.add_tier(None, None, "VIP", 9000, 2)
    event = services.create_event(None, "  Gala ")
    assert event.name == "Gala"
    assert list(event.tiers.values_list("name", "amount_minor")) == [
        ("Standard", 4000),
        ("VIP", 9000),
    ]
    assert PriceTier.objects.filter(event__isnull=True).count() == 2  # templates untouched
    assert str(event.tiers.first()) == "Standard"
    assert str(event) == "Gala"


def test_events_can_start_without_templates_and_need_a_name() -> None:
    services.add_tier(None, None, "Standard", 4000)
    assert services.create_event(None, "Plain", use_templates=False).tiers.count() == 0
    with pytest.raises(CatalogError, match="needs a name"):
        services.create_event(None, " ")


def test_tier_rules() -> None:
    event = services.create_event(None, "Gala")
    services.add_tier(None, event, "VIP", 9000)
    with pytest.raises(CatalogError, match="already used"):
        services.add_tier(None, event, "VIP", 1)
    with pytest.raises(CatalogError, match="negative"):
        services.add_tier(None, event, "Free", -1)
    with pytest.raises(CatalogError, match="needs a name"):
        services.add_tier(None, event, " ", 1)
    services.add_tier(None, None, "VIP", 9000)  # a template may share a name with an event tier
    with pytest.raises(CatalogError, match="already used"):
        services.add_tier(None, None, "VIP", 1)


def test_sections_can_only_use_the_events_own_tiers_and_known_sections() -> None:
    layout = make_layout()
    event = services.create_event(None, "Gala", layout=layout, use_templates=False)
    other = services.create_event(None, "Other", use_templates=False)
    foreign = services.add_tier(None, other, "Foreign", 1)
    own = services.add_tier(None, event, "Own", 1)
    with pytest.raises(CatalogError, match="own prices"):
        services.assign_sections(None, event, layout, {"A": foreign})
    with pytest.raises(CatalogError, match="Unknown section"):
        services.assign_sections(None, event, layout, {"Z": own})
    services.assign_sections(None, event, layout, {"A": own})
    services.assign_sections(None, event, layout, {"A": own})  # again: updated, not duplicated
    assert event.section_tiers.count() == 1


def test_a_price_change_applies_to_new_seats_only() -> None:
    event = make_event(make_layout())
    first = publish(event)
    services.change_tier_price(None, tier(event, "Front price"), 7000)
    later = publish(event, START + DAY)

    assert set(
        first.seats.filter(tier__name="Front price").values_list("price_minor", flat=True)
    ) == {5000}
    assert set(
        later.seats.filter(tier__name="Front price").values_list("price_minor", flat=True)
    ) == {7000}
    with pytest.raises(CatalogError, match="negative"):
        services.change_tier_price(None, tier(event, "Front price"), -1)


def test_an_occurrence_can_override_a_tier_price_before_publishing_only() -> None:
    layout = make_layout()
    event = make_event(layout)
    occurrence = make_occurrence(event)
    front = tier(event, "Front price")
    services.set_price_override(None, occurrence, front, 2500)
    services.set_price_override(None, occurrence, front, 2000)  # replaced
    assert OccurrencePrice.objects.filter(occurrence=occurrence).count() == 1

    occurrence = services.publish_occurrence(occurrence, now=NOW)
    assert set(occurrence.seats.filter(tier=front).values_list("price_minor", flat=True)) == {2000}
    with pytest.raises(CatalogError, match="published date"):
        services.set_price_override(None, occurrence, front, 1)

    draft = make_occurrence(event, START + DAY)
    services.set_price_override(None, draft, front, 100)
    services.set_price_override(None, draft, front, None)
    assert not draft.price_overrides.exists()
    foreign = tier(make_event(layout, "Other"), "Front price")
    with pytest.raises(CatalogError, match="different event"):
        services.set_price_override(None, draft, foreign, 1)


# ---- creating dates ----------------------------------------------------------------------------


def test_occurrence_creation_checks() -> None:
    event = make_event(make_layout())
    with pytest.raises(CatalogError, match="end after"):
        services.create_occurrence(None, event, START, START)
    bare = services.create_event(None, "Bare", use_templates=False)
    with pytest.raises(CatalogError, match="Choose a layout"):
        services.create_occurrence(None, bare, START, START + HOUR)
    with pytest.raises(CatalogError, match="close after"):
        make_occurrence(event, sales_close_at=START + HOUR)
    with pytest.raises(CatalogError, match="open before"):
        make_occurrence(event, public_sales_open_at=START + HOUR)
    with pytest.raises(CatalogError, match="Staff sales"):
        make_occurrence(event, staff_sales_open_at=START - DAY)


def test_default_sales_times_follow_the_event_opening() -> None:
    layout = make_layout()
    event = services.create_event(
        None, "Gala", layout=layout, sales_open_at=START - 14 * DAY, use_templates=False
    )
    occurrence = services.create_occurrence(None, event, START, START + 2 * HOUR)
    assert occurrence.public_sales_open_at == START - 14 * DAY
    assert occurrence.sales_close_at == START  # closing defaults to the start

    now_event = services.create_event(None, "Now", layout=make_layout("L2"), use_templates=False)
    occurrence = services.create_occurrence(None, now_event, START, START + 2 * HOUR)
    assert occurrence.public_sales_open_at <= START


# ---- publishing ---------------------------------------------------------------------------


def test_seats_are_created_at_publish_and_never_before() -> None:
    layout = make_layout()
    occurrence = make_occurrence(make_event(layout))
    assert occurrence.seats.count() == 0

    services.publish_occurrence(occurrence, make_user("manager"), now=NOW)

    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PUBLISHED
    assert occurrence.seats.count() == 6
    assert occurrence.package_version == layout.package_version
    front = occurrence.seats.filter(seat__section__key="A")
    back = occurrence.seats.filter(seat__section__key="B")
    assert set(front.values_list("price_minor", flat=True)) == {5000}
    assert set(back.values_list("price_minor", flat=True)) == {3000}
    assert AuditEntry.objects.filter(action="occurrence.published").exists()
    assert str(occurrence).startswith("Show at 2030-02-01")


def test_publishing_twice_publishes_once() -> None:
    occurrence = make_occurrence(make_event(make_layout()))
    services.publish_occurrence(occurrence, now=NOW)
    services.publish_occurrence(occurrence, now=NOW)
    assert occurrence.seats.count() == 6
    assert AuditEntry.objects.filter(action="occurrence.published").count() == 1


def test_a_failed_publish_leaves_no_seat_records() -> None:
    occurrence = make_occurrence(make_event(make_layout(accept=False)))
    with pytest.raises(CatalogError, match="not been confirmed"):
        services.publish_occurrence(occurrence, now=NOW)
    assert occurrence.seats.count() == 0
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.DRAFT


def test_publish_problems_are_all_reported() -> None:
    layout = make_layout(accept=False)
    event = services.create_event(None, "Gala", layout=layout, use_templates=False)
    occurrence = make_occurrence(event, START - 100 * DAY)
    codes = {p.code for p in services.publish_problems(occurrence, NOW)}
    assert {"past", "layout_not_accepted", "unpriced_sections"} <= codes

    occurrence.sales_close_at = occurrence.starts_at + HOUR
    assert "sales_times" in {p.code for p in services.publish_problems(occurrence, NOW)}


def test_a_layout_without_seats_in_service_cannot_be_published() -> None:
    layout = make_layout()
    event = make_event(layout)
    keys = [s.seat_key for s in layout.seats.all()]
    set_service_status(layout, keys, False, "Closed", make_user("manager"))
    occurrence = make_occurrence(event)
    assert "no_seats" in {p.code for p in services.publish_problems(occurrence, NOW)}


def test_seats_out_of_service_are_in_the_inventory_but_flagged() -> None:
    layout = make_layout()
    event = make_event(layout)
    set_service_status(layout, ["A1"], False, "Broken", make_user("manager"))
    occurrence = services.publish_occurrence(make_occurrence(event), now=NOW)
    assert services.availability_string(occurrence) == "OAAAAA"


def test_cancelled_occurrences_cannot_be_published() -> None:
    occurrence = make_occurrence(make_event(make_layout()))
    Occurrence.objects.filter(pk=occurrence.pk).update(status=Occurrence.CANCELLED)
    occurrence.refresh_from_db()
    assert [p.code for p in services.publish_problems(occurrence, NOW)] == ["cancelled"]


def test_extra_publish_checks_can_be_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        services, "_publish_checks", [lambda o: [Problem("payments", "No payment setup.")]]
    )
    with pytest.raises(CatalogError, match="No payment setup"):
        services.publish_occurrence(make_occurrence(make_event(make_layout())), now=NOW)


def test_register_publish_check_appends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "_publish_checks", [])
    services.register_publish_check(lambda o: [])
    assert len(services._publish_checks) == 1


# ---- the room is never used twice ---------------------------------------------------------


def test_overlapping_occurrences_in_one_room_cannot_both_be_published() -> None:
    event = make_event(make_layout())
    publish(event, START)
    clash = make_occurrence(event, START + HOUR)
    assert len(services.overlap_warnings(clash)) == 1
    with pytest.raises(CatalogError, match="already in use"):
        services.publish_occurrence(clash, now=NOW)
    assert clash.seats.count() == 0


def test_the_room_gap_is_part_of_the_busy_time() -> None:
    layout = make_layout(room=make_room(gap_minutes=30))
    event = make_event(layout)
    publish(event, START)  # busy until 20:30
    too_soon = make_occurrence(event, START + 2 * HOUR + timedelta(minutes=15))
    with pytest.raises(CatalogError, match="already in use"):
        services.publish_occurrence(too_soon, now=NOW)
    on_time = make_occurrence(event, START + 2 * HOUR + timedelta(minutes=30))
    services.publish_occurrence(on_time, now=NOW)  # starts exactly when the gap ends


def test_back_to_back_with_no_gap_is_fine_and_rooms_are_independent() -> None:
    event = make_event(make_layout())
    publish(event, START)
    publish(event, START + 2 * HOUR)
    other_layout = make_layout("L", room=make_room("Hall 2"))
    publish(make_event(other_layout, "Other show"), START)


def test_the_same_room_is_shared_by_every_layout_and_event() -> None:
    first = make_layout("Concert")
    second = make_layout("Conference", room=first.room)
    publish(make_event(first, "One"), START)
    clash = make_occurrence(make_event(second, "Two"), START + HOUR)
    with pytest.raises(CatalogError, match="already in use"):
        services.publish_occurrence(clash, now=NOW)


def test_overlap_is_refused_by_the_database_itself() -> None:
    event = make_event(make_layout())
    publish(event, START)
    other = make_occurrence(event, START + HOUR)
    with pytest.raises(Exception, match="room_not_used_twice"), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE catalog_occurrence SET status='published', busy_until=%s WHERE id=%s",
            [other.ends_at, other.pk],
        )


def test_drafts_never_block_and_unpublished_ones_release_the_room() -> None:
    event = make_event(make_layout())
    make_occurrence(event, START)  # a draft
    publish(event, START + HOUR)
    unpublished = publish(event, START + 4 * HOUR)
    services.unpublish_occurrence(unpublished)
    publish(event, START + 4 * HOUR)


# ---- changes after publishing -------------------------------------------------------------


def test_unpublishing_deletes_the_seat_records_while_nothing_is_taken() -> None:
    occurrence = publish(make_event(make_layout()))
    services.unpublish_occurrence(occurrence, make_user("manager"))
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.DRAFT
    assert occurrence.busy_until is None
    assert occurrence.package_version is None
    assert occurrence.seats.count() == 0
    services.unpublish_occurrence(occurrence)  # already a draft: nothing happens


def test_a_taken_seat_blocks_going_back_to_draft() -> None:
    occurrence = publish(make_event(make_layout()))
    occurrence.seats.filter(seat__seat_key="A1").update(
        status=OccurrenceSeat.SOLD, order_item_id=uuid.uuid4()
    )
    with pytest.raises(CatalogError, match="held, sold"):
        services.unpublish_occurrence(occurrence)
    assert occurrence.seats.count() == 6


def test_cancelled_dates_cannot_go_back_to_draft() -> None:
    occurrence = publish(make_event(make_layout()))
    Occurrence.objects.filter(pk=occurrence.pk).update(status=Occurrence.CANCELLED)
    with pytest.raises(CatalogError, match="cancelled"):
        services.unpublish_occurrence(occurrence)


def test_pause_and_resume() -> None:
    occurrence = publish(make_event(make_layout()))
    services.set_paused(occurrence, True)
    services.set_paused(occurrence, True)  # repeating changes nothing
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PAUSED
    services.set_paused(occurrence, False)
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PUBLISHED
    draft = make_occurrence(make_event(make_layout("X")), START)
    with pytest.raises(CatalogError, match="Only a published"):
        services.set_paused(draft, True)


def test_a_time_change_keeps_the_occurrences_identity_and_moves_the_sales_window() -> None:
    occurrence = publish(make_event(make_layout()))
    original_id, opens = occurrence.pk, occurrence.public_sales_open_at

    moved = services.reschedule_occurrence(occurrence, START + 3 * HOUR, START + 5 * HOUR)

    assert moved.pk == original_id
    assert Occurrence.objects.filter(pk=original_id).count() == 1
    assert moved.seats.count() == 6
    assert moved.public_sales_open_at == opens + 3 * HOUR
    assert moved.sales_close_at == moved.starts_at
    assert moved.busy_until == moved.ends_at


def test_reschedule_rules() -> None:
    event = make_event(make_layout())
    first = publish(event, START)
    second = publish(event, START + 3 * HOUR)
    with pytest.raises(CatalogError, match="already in use"):
        services.reschedule_occurrence(second, START + HOUR, START + 3 * HOUR)
    with pytest.raises(CatalogError, match="end after"):
        services.reschedule_occurrence(first, START, START)
    first.seats.filter(seat__seat_key="A1").update(
        status=OccurrenceSeat.SOLD, order_item_id=uuid.uuid4()
    )
    with pytest.raises(CatalogError, match="postponing"):
        services.reschedule_occurrence(first, START + DAY, START + DAY + 2 * HOUR)


def test_a_draft_can_be_moved_and_keeps_its_staff_sales_offset() -> None:
    event = make_event(make_layout())
    draft = make_occurrence(event, START, staff_sales_open_at=START - 10 * DAY)
    moved = services.reschedule_occurrence(draft, START + DAY, START + DAY + 2 * HOUR)
    assert moved.busy_until is None
    assert moved.staff_sales_open_at == START - 9 * DAY


def test_only_drafts_can_be_deleted() -> None:
    event = make_event(make_layout())
    draft = make_occurrence(event)
    services.delete_occurrence(draft, make_user("manager"))
    assert not Occurrence.objects.filter(pk=draft.pk).exists()
    published = publish(event, START)
    with pytest.raises(CatalogError, match="Only a draft"):
        services.delete_occurrence(published)


# ---- sale status --------------------------------------------------------------------------


def test_sale_status_at_the_opening_and_closing_boundaries() -> None:
    occurrence = publish(make_event(make_layout()))
    opens, closes = occurrence.public_sales_open_at, occurrence.sales_close_at
    one = timedelta(microseconds=1)

    assert services.sale_status(occurrence, opens - one) == "coming_soon"
    assert services.sale_status(occurrence, opens) == "on_sale"  # opening is inclusive
    assert services.sale_status(occurrence, closes - one) == "on_sale"
    assert services.sale_status(occurrence, closes) == "closed"  # closing is exclusive


def test_staff_sales_can_open_before_the_public() -> None:
    event = make_event(make_layout())
    occurrence = make_occurrence(event, staff_sales_open_at=START - 10 * DAY)
    occurrence = services.publish_occurrence(occurrence, now=NOW)
    between = START - 8 * DAY
    assert services.sale_status(occurrence, between) == "coming_soon"
    assert services.sale_status(occurrence, between, staff=True) == "on_sale"


def test_sale_status_for_drafts_paused_and_cancelled_dates() -> None:
    occurrence = make_occurrence(make_event(make_layout()))
    assert services.sale_status(occurrence, NOW) == "draft"
    services.publish_occurrence(occurrence, now=NOW)
    services.set_paused(occurrence, True)
    occurrence.refresh_from_db()
    assert services.sale_status(occurrence, NOW) == "paused"
    occurrence.status = Occurrence.CANCELLED
    assert services.sale_status(occurrence, NOW) == "cancelled"


def test_sale_status_uses_the_database_clock_by_default() -> None:
    assert abs((services.db_now() - datetime.now(UTC)).total_seconds()) < 5
    occurrence = publish(make_event(make_layout()))
    assert services.sale_status(occurrence) == "coming_soon"  # sales open in 2030


# ---- availability -------------------------------------------------------------------------


def test_the_availability_string_follows_seat_order() -> None:
    occurrence = publish(make_event(make_layout()))
    states = {
        "A1": OccurrenceSeat.SOLD,
        "A2": OccurrenceSeat.HELD,
        "B1": OccurrenceSeat.BLOCKED,
        "B2": OccurrenceSeat.RESERVED,
    }
    for key, status in states.items():
        occurrence.seats.filter(seat__seat_key=key).update(
            status=status,
            order_item_id=uuid.uuid4() if status == OccurrenceSeat.SOLD else None,
            hold_id=uuid.uuid4() if status == OccurrenceSeat.HELD else None,
            held_until=datetime.now(UTC) + timedelta(hours=1)
            if status == OccurrenceSeat.HELD
            else None,
        )
    # Buyers never learn why a seat is unavailable: a reserved seat shows as blocked to them.
    assert services.availability_string(occurrence) == "SHABBA"
    assert services.availability_string(occurrence, staff=True) == "SHABRA"


def test_a_sold_seat_stays_sold_even_if_later_marked_out_of_service() -> None:
    layout = make_layout()
    occurrence = publish(make_event(layout))
    occurrence.seats.filter(seat__seat_key="A1").update(
        status=OccurrenceSeat.SOLD, order_item_id=uuid.uuid4()
    )
    set_service_status(layout, ["A1", "A2"], False, "Broken", make_user("manager"))
    assert services.availability_string(occurrence).startswith("SO")


def test_the_tag_changes_only_when_the_string_changes() -> None:
    assert services.availability_tag("AAA") == services.availability_tag("AAA")
    assert services.availability_tag("AAA") != services.availability_tag("AAS")
    assert len(services.availability_tag("AAA")) == 16


def test_only_events_with_a_published_date_are_visible_to_buyers() -> None:
    layout = make_layout()
    make_occurrence(make_event(layout, "Hidden"))
    shown = make_event(layout, "Shown")
    publish(shown, START + DAY)
    assert list(services.visible_events()) == [shown]


# ---- bulk scheduling ----------------------------------------------------------------------


def test_bulk_scheduling_creates_drafts_in_the_tenants_time_zone() -> None:
    event = make_event(make_layout())
    days = [date(2030, 3, 1) + n * DAY for n in range(2)]

    made = services.bulk_schedule(
        None, event, days, [time(10, 0), time(13, 30)], 90, zone_name="Asia/Colombo"
    )

    assert len(made) == 4
    assert event.occurrences.count() == 4
    assert made[0].starts_at == datetime(2030, 3, 1, 4, 30, tzinfo=UTC)  # 10:00 in UTC+5:30
    assert made[0].ends_at - made[0].starts_at == timedelta(minutes=90)
    assert all(o.status == Occurrence.DRAFT for o in made)
    with pytest.raises(CatalogError, match="longer than zero"):
        services.bulk_schedule(None, event, days, [time(10, 0)], 0)


def test_bulk_scheduling_defaults_to_the_tenant_zone() -> None:
    event = make_event(make_layout())
    made = services.bulk_schedule(None, event, [date(2030, 3, 1)], [time(10, 0)], 60)
    assert made[0].starts_at == datetime(2030, 3, 1, 4, 30, tzinfo=UTC)


def test_publishing_many_reports_progress_and_is_safe_to_repeat() -> None:
    event = make_event(make_layout())
    ok = [make_occurrence(event, START + n * DAY) for n in range(2)]
    bad = make_occurrence(event, datetime(2020, 1, 1, tzinfo=UTC))  # already in the past
    ids = [o.pk for o in [*ok, bad]]

    first = services.publish_many(ids)
    again = services.publish_many(ids)

    assert first["published"] == 2
    assert list(first["failed"]) == [str(bad.pk)]
    assert again["published"] == 2  # already published ones are skipped quietly, not duplicated
    assert OccurrenceSeat.objects.filter(occurrence__in=ok).count() == 12


def test_a_start_in_the_past_says_so_instead_of_a_sales_time_error() -> None:
    event = make_event(make_layout())
    past = timezone.now() - timedelta(hours=2)

    with pytest.raises(CatalogError, match="start must be in the future"):
        services.create_occurrence(None, event, past, past + timedelta(hours=2))


def test_the_sales_opening_applies_to_upcoming_dates_even_when_published() -> None:
    event = make_event(make_layout())
    draft = make_occurrence(event, START)
    live = publish(event, START + DAY)
    early = make_occurrence(event, START + 2 * DAY, staff_sales_open_at=START - 30 * DAY)
    past = make_occurrence(event, START + 3 * DAY)
    Occurrence.objects.filter(pk=past.pk).update(
        starts_at=timezone.now() - DAY, ends_at=timezone.now()
    )
    opens = START - 10 * DAY

    services.set_sales_opening(None, event, opens)

    for occurrence in (draft, live, early):
        occurrence.refresh_from_db()
        assert occurrence.public_sales_open_at == opens
    assert early.staff_sales_open_at == START - 30 * DAY
    past.refresh_from_db()
    assert past.public_sales_open_at != opens
    with pytest.raises(CatalogError, match="before the date starts"):
        services.set_sales_opening(None, event, START)
    event.refresh_from_db()
    assert event.sales_open_at == opens


def test_a_chosen_opening_stays_when_a_date_moves() -> None:
    event = make_event(make_layout())
    draft = make_occurrence(event, START, staff_sales_open_at=START - 8 * DAY)
    services.set_sales_opening(None, event, START - 10 * DAY)
    draft.refresh_from_db()
    assert draft.staff_sales_open_at == START - 10 * DAY

    moved = services.reschedule_occurrence(draft, START + DAY, START + DAY + 2 * HOUR)

    assert moved.public_sales_open_at == START - 10 * DAY
    assert moved.sales_close_at == START + DAY
    with pytest.raises(CatalogError, match="before the date starts"):
        services.reschedule_occurrence(draft, START - 11 * DAY, START - 11 * DAY + HOUR)


def test_sales_cannot_open_after_an_early_close() -> None:
    event = make_event(make_layout())
    with pytest.raises(CatalogError, match="before they close"):
        make_occurrence(
            event, START, public_sales_open_at=START - DAY, sales_close_at=START - 2 * DAY
        )


def test_without_a_chosen_opening_it_moves_with_the_date() -> None:
    event = make_event(make_layout())
    draft = make_occurrence(event, START, public_sales_open_at=START - 3 * DAY)

    moved = services.reschedule_occurrence(draft, START + DAY, START + DAY + 2 * HOUR)

    assert moved.public_sales_open_at == START - 2 * DAY
    assert moved.staff_sales_open_at is None


def test_clearing_drafts_keeps_published_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    event = make_event(make_layout())
    make_occurrence(event, START)
    make_occurrence(event, START + DAY)
    live = publish(event, START + 2 * DAY)

    assert services.delete_drafts(event) == (2, 0)
    assert list(event.occurrences.all()) == [live]

    make_occurrence(event, START)

    def refuse(*args: object) -> None:
        raise ProtectedError("in use", set())

    monkeypatch.setattr(services, "delete_occurrence", refuse)
    assert services.delete_drafts(event) == (0, 1)
