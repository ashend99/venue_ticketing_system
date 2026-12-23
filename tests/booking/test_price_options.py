"""Several price options per section (for example Adult and Child), picked per seat."""

from datetime import timedelta

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import api, guest, on_sale_occurrence
from tests.catalog.helpers import make_event, make_layout, make_occurrence, tier
from venue_ticketing.booking import services
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat, PriceTier, SectionTier
from venue_ticketing.catalog.services import CatalogError

pytestmark = pytest.mark.django_db


def with_child_option() -> tuple[Occurrence, PriceTier, PriceTier]:
    """An on-sale showing where section A offers Front (5000) and Child (2000)."""
    occurrence = on_sale_occurrence()
    event = occurrence.event
    child = catalog.add_tier(None, event, "Child", 2000)
    front = tier(event, "Front price")
    catalog.assign_sections(None, event, occurrence.layout, {"A": [front, child]})
    return occurrence, front, child


def test_the_prices_endpoint_lists_each_sections_options_default_first() -> None:
    occurrence, _, child = with_child_option()

    body = api().get(f"/api/v1/occurrences/{occurrence.pk}/prices").json()

    assert [o["name"] for o in body["A"]] == ["Front price", "Child"]
    assert body["A"][1]["price_minor"] == 2000
    assert body["A"][1]["tier_id"] == str(child.pk)
    assert [o["name"] for o in body["B"]] == ["Back price"]
    assert api().get(f"/api/v1/occurrences/{occurrence.pk}/prices").status_code == 200


def test_a_quote_prices_each_seat_at_the_option_picked() -> None:
    occurrence, _, child = with_child_option()

    quote = services.quote(occurrence, ["A1", "A2"], {"A1": child.pk})

    assert [(i["tier"], i["price_minor"]) for i in quote.items] == [
        ("Child", 2000),
        ("Front price", 5000),
    ]
    assert quote.total_minor == 7000


def test_a_hold_and_its_order_keep_the_option_chosen_for_each_seat() -> None:
    occurrence, _, child = with_child_option()

    hold = services.create_hold(guest(), occurrence.pk, ["A1", "A2"], tiers={"A2": child.pk})
    order, _ = services.create_order(guest(), hold.pk, "buyer@example.com", "Bo", True)

    items = {i.seat_key: (i.tier_name, i.price_minor) for i in order.items.all()}
    assert items == {"A1": ("Front price", 5000), "A2": ("Child", 2000)}
    assert order.total_minor == 7000
    # The seat itself keeps its default price; only this sale used the other option.
    assert (
        OccurrenceSeat.objects.get(occurrence=occurrence, seat__seat_key="A2").price_minor == 5000
    )


def test_the_hold_answer_names_the_option_of_each_seat() -> None:
    occurrence, _, child = with_child_option()
    client = api()

    response = client.post(
        "/api/v1/holds",
        {"occurrence": str(occurrence.pk), "seat_keys": ["A1"], "tiers": {"A1": str(child.pk)}},
        format="json",
    )

    assert response.status_code == 201
    assert response.json()["items"][0]["tier"] == "Child"
    assert response.json()["total_minor"] == 2000


def test_an_option_the_section_does_not_offer_is_refused_and_holds_nothing() -> None:
    occurrence, _, _ = with_child_option()
    back = tier(occurrence.event, "Back price")

    response = api().post(
        "/api/v1/holds",
        {"occurrence": str(occurrence.pk), "seat_keys": ["A1"], "tiers": {"A1": str(back.pk)}},
        format="json",
    )

    assert response.status_code == 400
    assert response.json()["code"] == "price_invalid"
    assert not OccurrenceSeat.objects.filter(occurrence=occurrence, status="held").exists()


def test_desk_staff_pick_the_option_per_seat_too() -> None:
    occurrence, _, child = with_child_option()
    client = APIClient()
    client.force_authenticate(make_user("owner"))

    response = client.post(
        "/api/v1/admin/holds",
        {
            "occurrence": str(occurrence.pk),
            "seat_keys": ["A1", "B1"],
            "tiers": {"A1": str(child.pk)},
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.json()["total_minor"] == 2000 + 3000


def test_the_first_option_is_the_default_when_a_date_is_published() -> None:
    occurrence = on_sale_occurrence()
    event = occurrence.event
    child = catalog.add_tier(None, event, "Child", 2000)
    front = tier(event, "Front price")
    # Child is listed first, so a date published now prices unpicked seats at Child.
    catalog.assign_sections(None, event, occurrence.layout, {"A": [child, front]})
    later = make_occurrence(
        event,
        start=occurrence.starts_at + timedelta(days=1),
        public_sales_open_at=occurrence.public_sales_open_at,
    )

    published = catalog.publish_occurrence(later, now=occurrence.public_sales_open_at)

    seat = OccurrenceSeat.objects.get(occurrence=published, seat__seat_key="A1")
    assert (seat.tier.name, seat.price_minor) == ("Child", 2000)


def test_changing_the_options_replaces_the_old_list_and_needs_at_least_one() -> None:
    event = make_event(make_layout("Plan"), "Film")
    child = catalog.add_tier(None, event, "Child", 2000)
    front = tier(event, "Front price")
    layout = event.default_layout
    assert layout is not None

    catalog.assign_sections(None, event, layout, {"A": [front, child]})
    catalog.assign_sections(None, event, layout, {"A": [child]})

    assert list(
        SectionTier.objects.filter(event=event, section__key="A").values_list(
            "tier__name", flat=True
        )
    ) == ["Child"]
    with pytest.raises(CatalogError, match="at least one price"):
        catalog.assign_sections(None, event, layout, {"A": []})
