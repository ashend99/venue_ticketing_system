"""Removing a published event and what happens to sold tickets."""

from typing import Any
from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_online
from tests.catalog.helpers import make_occurrence
from venue_ticketing.approvals import services as approvals
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import removal, tasks
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import Event, Occurrence, OccurrenceSeat
from venue_ticketing.payments.models import Refund
from venue_ticketing.payments.providers import FakeProvider, get_provider
from venue_ticketing.tickets.models import Ticket

pytestmark = pytest.mark.django_db

A = "/api/v1/admin"


@pytest.fixture(autouse=True)
def fresh_provider() -> None:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    provider.fail_refund = False
    provider.refunds_made = {}
    provider.refund_calls_paid = 0


def _client(role: str = "owner", user: Any = None) -> APIClient:
    client = APIClient()
    client.force_authenticate(user or make_user(role))
    return client


def _sold() -> Occurrence:
    occurrence = on_sale_occurrence()
    paid_online(["A1", "A2"], 2, occurrence)
    return occurrence


def test_remove_and_refund_cancels_refunds_and_hides_the_event() -> None:
    occurrence = _sold()
    event = occurrence.event
    draft = make_occurrence(event, occurrence.starts_at.replace(year=2031))
    client = _client()
    url = f"{A}/events/{event.pk}/removal"
    assert client.get(url).json() == {"published": True, "showings": 1, "tickets": 2}

    response = client.post(url, {"tickets": "refund"}, format="json")

    assert response.status_code == 200
    occurrence.refresh_from_db()
    event.refresh_from_db()
    assert occurrence.status == Occurrence.CANCELLED
    assert event.removed_at is not None
    assert not Occurrence.objects.filter(pk=draft.pk).exists()
    assert not Ticket.objects.filter(status=Ticket.VALID).exists()
    assert Refund.objects.exists()
    assert event.refunds_pending == []
    assert AuditEntry.objects.filter(action="event.removed").exists()
    assert APIClient().get(f"/api/v1/events/{event.pk}").status_code == 404
    assert client.get(f"{A}/events").json() == []
    assert [e["id"] for e in client.get(f"{A}/events?removed=1").json()] == [str(event.pk)]
    assert client.get(url).status_code == 404
    with pytest.raises(catalog.CatalogError, match="removed"):
        make_occurrence(event, occurrence.starts_at.replace(year=2032))


def test_remove_and_cancel_leaves_refunds_for_later() -> None:
    occurrence = _sold()
    response = _client().post(
        f"{A}/events/{occurrence.event_id}/removal", {"tickets": "cancel"}, format="json"
    )
    assert response.json() == {"occurrences": [str(occurrence.pk)]}
    assert not Ticket.objects.filter(status=Ticket.VALID).exists()
    assert not Refund.objects.exists()


def test_remove_and_keep_tickets_stops_selling_only() -> None:
    occurrence = _sold()
    owner = make_user("owner")

    assert removal.remove_event(occurrence.event_id, owner, removal.KEEP) == []

    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PAUSED
    assert Ticket.objects.filter(status=Ticket.VALID).count() == 2
    assert OccurrenceSeat.objects.filter(occurrence=occurrence, status="sold").count() == 2
    with pytest.raises(catalog.CatalogError, match="cannot resume"):
        catalog.set_paused(occurrence, False, owner)
    showings_for_desk = _client().get(f"{A}/box-office/showings").json()
    assert showings_for_desk == []


def test_what_cannot_be_removed() -> None:
    owner = make_user("owner")
    occurrence = on_sale_occurrence()
    with pytest.raises(BookingError, match="Choose"):
        removal.remove_event(occurrence.event_id, owner, "maybe")
    with pytest.raises(BookingError, match="could not find"):
        removal.remove_event(uuid4(), owner, removal.KEEP)
    draft_only = catalog.create_event(None, "Draft only", use_templates=False)
    with pytest.raises(BookingError, match="never published"):
        removal.remove_event(draft_only.pk, owner, removal.KEEP)


def test_the_sweep_finishes_refunds_that_were_not_made() -> None:
    occurrence = _sold()
    removal.remove_event(occurrence.event_id, make_user("owner"), removal.REFUND)
    assert not Refund.objects.exists()

    assert tasks.resume_showing_jobs().get("removals") == 1

    assert Refund.objects.exists()
    assert Event.objects.get(pk=occurrence.event_id).refunds_pending == []
    assert tasks.finish_removal(str(occurrence.event_id)) == 0


def test_a_manager_needs_the_owners_approval_for_that_event_and_choice() -> None:
    occurrence = _sold()
    manager, owner = make_user("manager"), make_user("owner")
    client = _client(user=manager)
    url = f"{A}/events/{occurrence.event_id}/removal"
    assert client.post(url, {"tickets": "keep"}, format="json").status_code == 403

    def approved(payload: dict[str, str]) -> str:
        approval = approvals.request_approval(manager, "event.delete", "Delete it", payload)
        approvals.approve(approval, owner)
        return str(approval.pk)

    other = approved({"event_id": str(uuid4()), "tickets": "keep"})
    refused = client.post(url, {"tickets": "keep", "approval_id": other}, format="json")
    assert refused.status_code == 403
    mine = approved({"event_id": str(occurrence.event_id), "tickets": "keep"})
    done = client.post(url, {"tickets": "keep", "approval_id": mine}, format="json")
    assert done.status_code == 200
    assert _client("box_office").get(url).status_code == 403


def test_keeping_tickets_of_a_paused_showing_leaves_it_paused() -> None:
    occurrence = _sold()
    owner = make_user("owner")
    catalog.set_paused(occurrence, True, owner)

    removal.remove_event(occurrence.event_id, owner, removal.KEEP)

    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PAUSED
