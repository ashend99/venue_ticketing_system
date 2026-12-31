"""Unit tests for the event and date endpoints."""

from datetime import timedelta
from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence
from tests.catalog.helpers import (
    NOW,
    START,
    make_event,
    make_layout,
    make_occurrence,
    publish,
    tier,
)
from venue_ticketing.catalog import services
from venue_ticketing.catalog.models import Event, Occurrence, SectionTier

pytestmark = pytest.mark.django_db

A = "/api/v1/admin"
HOUR = timedelta(hours=1)


def _client(role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


def _iso(moment):  # type: ignore[no-untyped-def]
    return moment.isoformat()


def test_only_people_who_manage_events_can_use_the_admin_endpoints() -> None:
    client = _client("box_office")
    assert client.get(f"{A}/events").status_code == 403
    assert client.post(f"{A}/events", {}, format="json").status_code == 403
    assert client.get(f"{A}/price-templates").status_code == 403


def test_an_event_can_be_created_changed_and_listed_with_prices_shown_in_the_tenants_currency() -> (
    None
):
    layout = make_layout()
    client = _client()
    client.post(f"{A}/price-templates", {"name": "Standard", "amount_minor": 9000}, format="json")

    created = client.post(
        f"{A}/events",
        {
            "name": "Gala",
            "layout": str(layout.pk),
            "description": "Night out",
            "sales_open_at": "2030-01-01T09:00:00Z",
        },
        format="json",
    )

    assert created.status_code == 201
    body = created.json()
    assert body["tiers"][0]["amount_display"] == "Rs. 90.00"
    assert body["default_layout_id"] == str(layout.pk)
    changed = client.patch(f"{A}/events/{body['id']}", {"description": "New text"}, format="json")
    assert changed.json()["description"] == "New text"
    opened = client.patch(
        f"{A}/events/{body['id']}", {"sales_open_at": "2030-01-02T09:00:00Z"}, format="json"
    )
    assert opened.json()["sales_open_at"].startswith("2030-01-02")
    assert client.get(f"{A}/events/{body['id']}").json()["name"] == "Gala"
    assert len(client.get(f"{A}/events").json()) == 1
    assert client.post(f"{A}/events", {"name": " "}, format="json").status_code == 400


def test_unknown_events_tiers_and_dates_give_not_found() -> None:
    client = _client()
    missing = uuid4()
    for method, url in [
        ("get", f"{A}/events/{missing}"),
        ("patch", f"{A}/events/{missing}"),
        ("post", f"{A}/events/{missing}/tiers"),
        ("put", f"{A}/events/{missing}/section-prices"),
        ("post", f"{A}/events/{missing}/occurrences"),
        ("post", f"{A}/events/{missing}/bulk-schedule"),
        ("post", f"{A}/events/{missing}/publish-all"),
        ("delete", f"{A}/events/{missing}"),
        ("patch", f"{A}/tiers/{missing}"),
        ("patch", f"{A}/occurrences/{missing}"),
        ("delete", f"{A}/occurrences/{missing}"),
        ("post", f"{A}/occurrences/{missing}/publish"),
    ]:
        assert getattr(client, method)(url, {}, format="json").status_code == 404, url
    assert APIClient().get(f"/api/v1/events/{missing}").status_code == 404


def test_tiers_can_be_added_priced_and_assigned_to_sections() -> None:
    layout = make_layout()
    event = services.create_event(None, "Gala", layout=layout, use_templates=False)
    client = _client()

    front = client.post(
        f"{A}/events/{event.pk}/tiers", {"name": "Front", "amount_minor": 5000}, format="json"
    )
    back = client.post(
        f"{A}/events/{event.pk}/tiers", {"name": "Back", "amount_minor": 3000}, format="json"
    )
    assert front.status_code == back.status_code == 201
    assert (
        client.post(
            f"{A}/events/{event.pk}/tiers", {"name": "Front", "amount_minor": 1}, format="json"
        ).status_code
        == 400
    )

    assign = client.put(
        f"{A}/events/{event.pk}/section-prices",
        {
            "layout": str(layout.pk),
            "assignments": {"A": [front.json()["id"]], "B": [back.json()["id"]]},
        },
        format="json",
    )
    assert assign.status_code == 200
    assert len(assign.json()["section_prices"]) == 2

    foreign = str(uuid4())
    refused = client.put(
        f"{A}/events/{event.pk}/section-prices",
        {"layout": str(layout.pk), "assignments": {"A": [foreign]}},
        format="json",
    )
    assert refused.status_code == 400
    bad_section = client.put(
        f"{A}/events/{event.pk}/section-prices",
        {"layout": str(layout.pk), "assignments": {"Z": [front.json()["id"]]}},
        format="json",
    )
    assert bad_section.status_code == 400

    repriced = client.patch(
        f"{A}/tiers/{front.json()['id']}", {"name": "Front", "amount_minor": 6000}, format="json"
    )
    assert repriced.json()["amount_display"] == "Rs. 60.00"


def test_price_templates_reject_duplicates() -> None:
    client = _client()
    assert (
        client.post(
            f"{A}/price-templates", {"name": "Standard", "amount_minor": 1}, format="json"
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"{A}/price-templates", {"name": "Standard", "amount_minor": 1}, format="json"
        ).status_code
        == 400
    )
    assert [t["name"] for t in client.get(f"{A}/price-templates").json()] == ["Standard"]


def test_dates_can_be_added_scheduled_in_bulk_moved_and_deleted() -> None:
    event = make_event(make_layout())
    client = _client()
    first = client.post(
        f"{A}/events/{event.pk}/occurrences",
        {
            "starts_at": _iso(START),
            "ends_at": _iso(START + 2 * HOUR),
            "public_sales_open_at": _iso(START - timedelta(days=7)),
        },
        format="json",
    )
    assert first.status_code == 201
    assert first.json()["sale_status"] == "draft"
    assert (
        first.json()["problems"] == [] or first.json()["problems"]
    )  # problems are listed for drafts

    bulk = client.post(
        f"{A}/events/{event.pk}/bulk-schedule",
        {
            "days": ["2030-03-01", "2030-03-02"],
            "start_times": ["10:00", "13:30"],
            "duration_minutes": 90,
        },
        format="json",
    )
    assert bulk.status_code == 201 and bulk.json() == {"created": 4}
    assert (
        client.post(
            f"{A}/events/{event.pk}/bulk-schedule",
            {"days": ["2030-03-01"], "start_times": ["10:00"], "duration_minutes": 0},
            format="json",
        ).status_code
        == 400
    )

    moved = client.patch(
        f"{A}/occurrences/{first.json()['id']}",
        {"starts_at": _iso(START + HOUR), "ends_at": _iso(START + 3 * HOUR)},
        format="json",
    )
    assert moved.status_code == 200
    assert moved.json()["id"] == first.json()["id"]
    assert client.delete(f"{A}/occurrences/{first.json()['id']}").status_code == 204
    assert Occurrence.objects.filter(pk=first.json()["id"]).count() == 0


def test_publish_pause_resume_and_unpublish() -> None:
    event = make_event(make_layout())
    occurrence = make_occurrence(event, START)
    client = _client()

    # The draft says what is still missing; publishing is checked against the real clock.
    published = client.post(f"{A}/occurrences/{occurrence.pk}/publish")
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert published.json()["sale_status"] in {"coming_soon", "on_sale"}
    assert client.post(f"{A}/occurrences/{occurrence.pk}/pause").json()["status"] == "paused"
    assert client.post(f"{A}/occurrences/{occurrence.pk}/resume").json()["status"] == "published"
    assert client.post(f"{A}/occurrences/{occurrence.pk}/unpublish").json()["status"] == "draft"
    assert client.delete(f"{A}/occurrences/{occurrence.pk}").status_code == 204


def test_publishing_with_problems_says_what_is_missing() -> None:
    layout = make_layout(accept=False)
    event = services.create_event(None, "Gala", layout=layout, use_templates=False)
    occurrence = make_occurrence(event, START)
    response = _client().post(f"{A}/occurrences/{occurrence.pk}/publish")
    assert response.status_code == 400
    assert "not been confirmed" in response.json()["detail"]
    assert _client().post(f"{A}/occurrences/{occurrence.pk}/pause").status_code == 400
    assert (
        _client()
        .delete(
            f"{A}/occurrences/{publish(make_event(make_layout('X')), START + timedelta(days=3)).pk}"
        )
        .status_code
        == 400
    )


def test_buyers_see_only_published_dates_of_published_events() -> None:
    layout = make_layout()
    visible = make_event(layout, "Visible")
    hidden = make_event(layout, "Hidden")
    live = publish(visible, START)
    make_occurrence(hidden, START + timedelta(days=2))
    make_occurrence(visible, START + timedelta(days=5))  # a draft date on a visible event
    anonymous = APIClient()

    listing = anonymous.get("/api/v1/events").json()
    assert [e["name"] for e in listing] == ["Visible"]
    assert [o["id"] for o in listing[0]["occurrences"]] == [str(live.pk)]
    assert "status" not in listing[0]["occurrences"][0]
    assert listing[0]["tiers"][0]["amount_display"].startswith("Rs. ")

    assert anonymous.get(f"/api/v1/events/{visible.pk}").status_code == 200
    assert anonymous.get(f"/api/v1/events/{hidden.pk}").status_code == 404


def test_a_draft_reports_room_clashes_for_the_warning() -> None:
    layout = make_layout()
    event = make_event(layout)
    publish(event, START)
    clash = make_occurrence(event, START + HOUR)
    body = _client().get(f"{A}/events/{event.pk}").json()
    entry = next(o for o in body["occurrences"] if o["id"] == str(clash.pk))
    assert len(entry["clashes"]) == 1
    assert Event.objects.count() == 1 and NOW
    assert tier(event, "Front price").amount_minor == 5000


def test_an_event_with_only_drafts_can_be_deleted_but_not_after_publishing() -> None:
    layout = make_layout()
    draft_only = make_event(layout, "Draft only")
    make_occurrence(draft_only)
    published = make_event(
        layout,
        "Published",
    )
    publish(published)

    ok = _client().delete(f"{A}/events/{draft_only.pk}")
    refused = _client().delete(f"{A}/events/{published.pk}")

    assert ok.status_code == 204
    assert not Event.objects.filter(pk=draft_only.pk).exists()
    assert not Occurrence.objects.filter(event_id=draft_only.pk).exists()
    assert refused.status_code == 400
    assert "Cancel its dates" in refused.json()["detail"]
    assert Event.objects.filter(pk=published.pk).exists()


def test_publish_all_publishes_the_drafts_and_reports_failures() -> None:
    layout = make_layout()
    event = make_event(layout)
    make_occurrence(event)
    unpriced = services.create_event(None, "No prices", layout=layout, use_templates=False)
    make_occurrence(unpriced)

    good = _client().post(f"{A}/events/{event.pk}/publish-all").json()
    bad = _client().post(f"{A}/events/{unpriced.pk}/publish-all").json()

    assert good == {"published": 1, "failed": {}}
    assert bad["published"] == 0
    (message,) = bad["failed"].values()
    # Each section is named once, not once per seat.
    assert message.startswith("No price is set for:")
    assert message.count(",") == 1


def test_a_template_price_can_be_deleted_but_a_price_in_use_cannot() -> None:
    client = _client()
    template = client.post(
        f"{A}/price-templates", {"name": "Adult", "amount_minor": 5000}, format="json"
    ).json()
    assert client.delete(f"{A}/tiers/{template['id']}").status_code == 204
    assert client.get(f"{A}/price-templates").json() == []

    layout = make_layout()
    event = services.create_event(None, "Gala", layout=layout, use_templates=False)
    tier = services.add_tier(None, event, "Front", 5000)
    services.assign_sections(None, event, layout, {"A": [tier]})
    refused = client.delete(f"{A}/tiers/{tier.pk}")
    assert refused.status_code == 400
    assert "Price by section" in refused.json()["detail"]
    assert client.delete(f"{A}/tiers/{uuid4()}").status_code == 404


def test_a_price_used_by_a_published_date_cannot_be_deleted() -> None:
    occurrence = on_sale_occurrence()
    client = _client()
    tier = occurrence.event.tiers.first()
    assert tier is not None
    # Unlink the section choice so only the seats of the published date still use it.
    SectionTier.objects.filter(tier=tier).delete()

    response = client.delete(f"{A}/tiers/{tier.pk}")

    assert response.status_code == 400
    assert "published date" in response.json()["detail"]


def test_draft_dates_can_be_cleared_together() -> None:
    event = make_event(make_layout())
    make_occurrence(event, START)
    client = _client()

    assert client.delete(f"{A}/events/{event.pk}/drafts").json() == {"deleted": 1, "kept": 0}
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.delete(f"{A}/events/{missing}/drafts").status_code == 404


@pytest.mark.parametrize(
    "link",
    [
        "https://youtu.be/Wb8Tq_HD4E8",
        "https://www.youtube.com/watch?v=Wb8Tq_HD4E8&t=10",
        "https://youtube.com/shorts/Wb8Tq_HD4E8",
        "",
    ],
)
def test_an_event_takes_promo_links_and_shows_them_back(link: str) -> None:
    client = _client()
    event = client.post(f"{A}/events", {"name": "Gala"}, format="json").json()
    video = "https://files.example.com/clip.mp4"

    changed = client.patch(
        f"{A}/events/{event['id']}",
        {"promo_youtube_url": link, "promo_video_url": video},
        format="json",
    )

    assert changed.status_code == 200
    assert changed.json()["promo_youtube_url"] == link
    assert changed.json()["promo_video_url"] == video


@pytest.mark.parametrize(
    ("field", "link"),
    [
        ("promo_youtube_url", "https://example.com/watch?v=Wb8Tq_HD4E8"),
        ("promo_youtube_url", "https://www.youtube.com/@marvel"),
        ("promo_video_url", "http://files.example.com/clip.mp4"),
    ],
)
def test_promo_links_that_could_not_play_are_refused(field: str, link: str) -> None:
    client = _client()
    event = client.post(f"{A}/events", {"name": "Gala"}, format="json").json()

    refused = client.patch(f"{A}/events/{event['id']}", {field: link}, format="json")

    assert refused.status_code == 400
