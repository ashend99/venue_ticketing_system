"""Unit tests for request IDs, logs and metrics."""

import json
import logging

import pytest
from django.test import Client, override_settings

from venue_ticketing.events.services import emit
from venue_ticketing.observability.context import RequestIdFilter, request_id_var
from venue_ticketing.observability.metrics import registry


def test_every_response_carries_a_request_id() -> None:
    response = Client().get("/health/live")
    assert len(response["X-Request-ID"]) == 32


def test_a_sensible_incoming_request_id_is_kept() -> None:
    response = Client().get("/health/live", headers={"X-Request-ID": "trace-1234-abcd"})
    assert response["X-Request-ID"] == "trace-1234-abcd"


@pytest.mark.parametrize(
    "bad", ["short", "has spaces in it!!", "x" * 100, "<script>alert(1)</script>"]
)
def test_unsafe_incoming_request_ids_are_replaced(bad: str) -> None:
    response = Client().get("/health/live", headers={"X-Request-ID": bad})
    assert response["X-Request-ID"] != bad
    assert len(response["X-Request-ID"]) == 32


def test_the_request_log_line_has_the_id_and_no_personal_data(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="venue_ticketing.request"):
        Client().get(
            "/health/live?email=ana@example.com", headers={"X-Request-ID": "trace-1234-abcd"}
        )

    record = next(r for r in caplog.records if r.name == "venue_ticketing.request")
    assert record.route == "health/live"
    assert record.status == 200
    assert "ana@example.com" not in json.dumps(record.__dict__, default=str)


def test_the_log_filter_adds_the_current_request_id() -> None:
    record = logging.LogRecord("x", logging.INFO, "f", 1, "m", None, None)
    token = request_id_var.set("abc")
    try:
        assert RequestIdFilter().filter(record) is True
    finally:
        request_id_var.reset(token)
    assert record.request_id == "abc"


def test_requests_are_counted_by_route_pattern_not_real_path() -> None:
    Client().get("/api/v1/admin/roles/00000000-0000-0000-0000-000000000000")
    Client().get("/no/such/path/john-smith")
    body = _scrape()
    assert 'route="api/v1/admin/roles/<uuid:role_id>"' in body
    assert 'route="unmatched"' in body
    assert "john-smith" not in body
    assert "00000000-0000" not in body


def _scrape() -> str:
    from prometheus_client import generate_latest

    return generate_latest(registry).decode()


def test_the_metrics_endpoint_is_off_without_a_token() -> None:
    assert Client().get("/metrics").status_code == 404


@pytest.mark.django_db
@override_settings(METRICS_TOKEN="s3cret-token")
def test_the_metrics_endpoint_needs_the_token() -> None:
    emit("a.b")
    client = Client()
    assert client.get("/metrics").status_code == 403
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 403

    response = client.get("/metrics", headers={"Authorization": "Bearer s3cret-token"})

    assert response.status_code == 200
    body = response.content.decode()
    assert "vts_http_requests_total" in body
    assert "vts_outbox_events_pending 1.0" in body
