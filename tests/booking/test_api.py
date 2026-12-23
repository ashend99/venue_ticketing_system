"""The buyer API end to end: cookie, availability, holds, orders, links, find-my-tickets."""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from tests.booking.helpers import api, on_sale_occurrence, pending_order
from venue_ticketing.booking import services
from venue_ticketing.booking.models import Hold, Order, TicketListLink
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments.models import Payment
from venue_ticketing.payments.providers import FakeProvider, get_provider

pytestmark = pytest.mark.django_db


def provider() -> FakeProvider:
    result = get_provider()
    assert isinstance(result, FakeProvider)
    return result


@pytest.fixture(autouse=True)
def clean_state() -> None:
    cache.clear()
    provider().fail_checkout = False


def hold(client: APIClient, occurrence: Occurrence, keys: list[str]) -> Any:
    return client.post(
        "/api/v1/holds", {"occurrence": str(occurrence.pk), "seat_keys": keys}, format="json"
    )


def checkout(client: APIClient, hold_id: str, **extra: Any) -> Any:
    body = {"hold": hold_id, "email": "buyer@example.com", "terms_accepted": True, **extra}
    return client.post("/api/v1/orders", body, format="json")


def paid_order() -> tuple[Order, str]:
    order, token = pending_order()
    services.finalise_paid_order(order.pk)
    order.refresh_from_db()
    return order, token


def test_availability_is_public_and_cached_with_a_tag() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    first = client.get(f"/api/v1/occurrences/{occurrence.pk}/availability")
    assert first.status_code == 200
    assert first.json()["availability"] == "AAAAAA"
    assert first.json()["sale_status"] == "on_sale"
    again = client.get(
        f"/api/v1/occurrences/{occurrence.pk}/availability",
        headers={"If-None-Match": first["ETag"]},
    )
    assert again.status_code == 304


def test_a_date_not_on_sale_shows_no_seat_statuses() -> None:
    occurrence = on_sale_occurrence()
    Occurrence.objects.filter(pk=occurrence.pk).update(
        public_sales_open_at=timezone.now() + timedelta(days=1)
    )
    body = api().get(f"/api/v1/occurrences/{occurrence.pk}/availability").json()
    assert body["sale_status"] == "coming_soon"
    assert "availability" not in body


def test_unknown_dates_are_not_found() -> None:
    assert api().get(f"/api/v1/occurrences/{uuid.uuid4()}/availability").status_code == 404


def test_quote_returns_the_exact_breakdown() -> None:
    occurrence = on_sale_occurrence()
    response = api().post(
        f"/api/v1/occurrences/{occurrence.pk}/quote", {"seat_keys": ["A1", "B1"]}, format="json"
    )
    assert response.json()["total_minor"] == 8000
    assert response.json()["items"][0]["tier"] == "Front price"
    unknown = api().post(
        f"/api/v1/occurrences/{occurrence.pk}/quote", {"seat_keys": ["Z1"]}, format="json"
    )
    assert unknown.status_code == 409


def test_the_first_hold_sets_a_signed_http_only_cookie_and_current_returns_it() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    response = hold(client, occurrence, ["A1"])
    assert response.status_code == 201
    cookie = response.cookies["vt_guest"]
    assert cookie["httponly"]
    assert cookie["samesite"] == "Lax"
    current = client.get("/api/v1/holds/current")
    assert current.json()["id"] == response.json()["id"]
    assert current.json()["seconds_left"] > 0
    assert "vt_guest" not in hold(client, occurrence, ["A2"]).cookies


def test_current_hold_is_404_without_a_hold_or_with_a_tampered_cookie() -> None:
    assert api().get("/api/v1/holds/current").status_code == 404
    client = api()
    client.cookies["vt_guest"] = "tampered"
    assert client.get("/api/v1/holds/current").status_code == 404


def test_a_clash_returns_409_with_every_seat_key() -> None:
    occurrence = on_sale_occurrence()
    hold(api(), occurrence, ["A1", "A2"])
    response = hold(api(), occurrence, ["A1", "A2", "B1"])
    assert response.status_code == 409
    assert response.json()["code"] == "seat_unavailable"
    assert response.json()["seat_keys"] == ["A1", "A2"]


def test_the_same_idempotency_key_returns_the_same_hold() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    body = {"occurrence": str(occurrence.pk), "seat_keys": ["A1"]}
    headers = {"Idempotency-Key": "k1"}
    first = client.post("/api/v1/holds", body, format="json", headers=headers)
    second = client.post("/api/v1/holds", body, format="json", headers=headers)
    assert first.json()["id"] == second.json()["id"]
    assert Hold.objects.count() == 1


def test_a_hold_can_be_read_and_released_only_by_its_guest() -> None:
    occurrence = on_sale_occurrence()
    mine = api()
    hold_id = hold(mine, occurrence, ["A1"]).json()["id"]
    assert mine.get(f"/api/v1/holds/{hold_id}").status_code == 200
    stranger = api()
    assert stranger.get(f"/api/v1/holds/{hold_id}").status_code == 403
    assert stranger.delete(f"/api/v1/holds/{hold_id}").status_code == 403
    assert mine.delete(f"/api/v1/holds/{hold_id}").status_code == 204
    assert mine.get("/api/v1/holds/current").status_code == 404


def test_orders_need_the_cookie_and_the_terms() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    assert checkout(api(), hold_id).json()["code"] == "cookies_required"
    assert checkout(client, hold_id, terms_accepted=False).json()["code"] == "terms_required"


def test_checkout_creates_the_order_and_a_payment_session() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1", "B1"]).json()["id"]
    response = checkout(client, hold_id, name="Bo", marketing_consent=True)
    assert response.status_code == 201
    body = response.json()
    assert body["payment"] == "ready"
    assert body["checkout_url"].startswith("http")
    assert body["order_token"]
    assert body["tickets"] == []
    assert body["total_minor"] == 8000
    assert Payment.objects.count() == 1
    assert Order.objects.get().marketing_consent is True


def test_a_provider_outage_still_returns_the_order_and_a_retry_works() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    provider().fail_checkout = True
    body = checkout(client, hold_id).json()
    assert body["payment"] == "payment_unavailable"
    provider().fail_checkout = False
    assert client.post(f"/api/v1/orders/{body['id']}/checkout").json()["payment"] == "ready"


def test_checkout_can_be_deferred_and_is_idempotent() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    body = {"hold": hold_id, "email": "a@b.co", "terms_accepted": True, "start_checkout": False}
    headers = {"Idempotency-Key": "order-1"}
    first = client.post("/api/v1/orders", body, format="json", headers=headers)
    again = client.post("/api/v1/orders", body, format="json", headers=headers)
    assert first.json()["payment"] == "not_started"
    assert first.json()["id"] == again.json()["id"]
    assert Order.objects.count() == 1


def test_a_zero_price_checkout_is_paid_at_once() -> None:
    occurrence = on_sale_occurrence(price_front=0)
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    body = checkout(client, hold_id).json()
    assert body["payment"] == "not_required"
    assert body["status"] == "paid"
    assert len(body["tickets"]) == 1


def test_the_order_link_works_only_with_its_secret() -> None:
    order, token = paid_order()
    stranger = api()
    assert stranger.get(f"/api/v1/orders/{order.pk}").status_code == 404
    assert stranger.get(f"/api/v1/orders/{order.pk}?token=wrong").status_code == 404
    assert stranger.get(f"/api/v1/orders/{uuid.uuid4()}?token={token}").status_code == 404
    ok = stranger.get(f"/api/v1/orders/{order.pk}?token={token}")
    assert ok.status_code == 200
    assert len(ok.json()["tickets"]) == 2
    header = stranger.get(f"/api/v1/orders/{order.pk}", headers={"X-Order-Token": token})
    assert header.status_code == 200


def test_the_order_link_stops_working_long_after_the_event(monkeypatch: Any) -> None:
    order, token = paid_order()
    # Move the clock to 31 days after the occurrence ended.
    later = order.occurrence.ends_at + timedelta(days=31)
    monkeypatch.setattr("venue_ticketing.booking.access.timezone.now", lambda: later)
    assert api().get(f"/api/v1/orders/{order.pk}?token={token}").status_code == 404


def test_the_guest_cookie_opens_its_own_order_without_the_link() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    order_id = checkout(client, hold_id).json()["id"]
    unpaid = client.get(f"/api/v1/orders/{order_id}").json()
    assert unpaid["status"] == "pending"
    assert unpaid["tickets"] == []


def test_ticket_files_need_a_paid_order_and_access() -> None:
    occurrence = on_sale_occurrence()
    client = api()
    hold_id = hold(client, occurrence, ["A1"]).json()["id"]
    order_id = checkout(client, hold_id).json()["id"]
    assert client.get(f"/api/v1/orders/{order_id}/tickets.pdf").status_code == 409
    assert client.post(f"/api/v1/orders/{order_id}/resend").status_code == 409
    order = Order.objects.get(pk=order_id)
    services.finalise_paid_order(order.pk)
    pdf = client.get(f"/api/v1/orders/{order_id}/tickets.pdf")
    assert pdf.status_code == 200
    assert pdf["Content-Type"] == "application/pdf"
    ticket = order.items.get().tickets.get()
    qr = client.get(f"/api/v1/orders/{order_id}/tickets/{ticket.pk}/qr.svg")
    assert qr.status_code == 200
    assert b"<svg" in qr.content
    missing = client.get(f"/api/v1/orders/{order_id}/tickets/{uuid.uuid4()}/qr.svg")
    assert missing.status_code == 404
    assert api().get(f"/api/v1/orders/{order_id}/tickets.pdf").status_code == 404
    mail.outbox.clear()
    assert client.post(f"/api/v1/orders/{order_id}/resend").json() == {"status": "sent"}
    assert len(mail.outbox) == 1


def test_find_my_tickets_says_whether_the_email_was_found_and_sends_a_one_time_link() -> None:
    order, _ = paid_order()
    mail.outbox.clear()
    client = api()
    url = "/api/v1/my-tickets/email-link"
    known = client.post(url, {"email": "buyer@example.com"}, format="json")
    unknown = client.post(url, {"email": "nobody@example.com"}, format="json")
    assert known.json()["status"] == "sent"
    assert "buyer@example.com" in known.json()["detail"]
    assert unknown.json()["status"] == "not_found"
    assert "nobody@example.com" in unknown.json()["detail"]
    assert len(mail.outbox) == 1
    token = mail.outbox[0].body.split("token=")[1].split()[0]
    opened = client.get(f"/api/v1/my-tickets?token={token}")
    assert opened.status_code == 200
    assert opened.json()["orders"][0]["reference"] == order.reference
    assert client.get("/api/v1/my-tickets").status_code == 200
    assert api().get(f"/api/v1/my-tickets?token={token}").status_code == 403
    assert len(client.get(f"/api/v1/orders/{order.pk}").json()["tickets"]) == 2


def test_an_expired_ticket_list_link_is_refused() -> None:
    paid_order()
    api().post("/api/v1/my-tickets/email-link", {"email": "buyer@example.com"}, format="json")
    token = mail.outbox[-1].body.split("token=")[1].split()[0]
    TicketListLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert api().get(f"/api/v1/my-tickets?token={token}").status_code == 403
    assert api().get("/api/v1/my-tickets").status_code == 403


def test_find_my_tickets_can_be_switched_off_and_is_limited_per_email() -> None:
    paid_order()
    mail.outbox.clear()
    settings = TenantSettings.load()
    settings.find_my_tickets_enabled = False
    settings.save()
    url = "/api/v1/my-tickets/email-link"
    off = api().post(url, {"email": "buyer@example.com"}, format="json")
    assert off.json()["status"] == "disabled"
    assert not mail.outbox
    settings.find_my_tickets_enabled = True
    settings.save()
    answers = [
        api().post(url, {"email": "buyer@example.com"}, format="json").json()["status"]
        for _ in range(4)
    ]
    assert answers == ["sent", "sent", "sent", "too_many"]
    assert len(mail.outbox) == 3
    # The fifth request in a minute from one address is stopped by the per-address limit.
    assert api().post(url, {"email": "other@example.com"}, format="json").status_code == 429


def test_a_tampered_ticket_list_session_is_ignored() -> None:
    client = api()
    client.cookies["vt_list"] = "tampered"
    assert client.get("/api/v1/my-tickets").status_code == 403


def test_names_read_well_in_the_admin() -> None:
    order, _ = paid_order()
    assert str(order) == order.reference
    assert str(order.contact) == "buyer@example.com"
