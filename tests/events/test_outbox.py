"""Unit tests for the outbox."""

from collections.abc import Iterator

import pytest

from venue_ticketing.events import services
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.events.tasks import publish_pending_events

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_handlers() -> Iterator[None]:
    services.clear_handlers()
    yield
    services.clear_handlers()


def test_emit_saves_a_waiting_event() -> None:
    event = services.emit("order.paid", {"order": "1"})
    assert event.published_at is None
    assert event.payload == {"order": "1"}
    assert str(event) == "order.paid"


def test_waiting_events_are_delivered_once_in_order() -> None:
    seen: list[str] = []
    services.subscribe("a", lambda e: seen.append(f"a{e.payload['n']}"))
    services.emit("a", {"n": 1})
    services.emit("a", {"n": 2})

    assert services.publish_pending() == 2
    assert services.publish_pending() == 0

    assert seen == ["a1", "a2"]
    assert not OutboxEvent.objects.filter(published_at__isnull=True).exists()


def test_events_without_handlers_are_still_marked_delivered() -> None:
    services.emit("nobody.listens")
    assert services.publish_pending() == 1


def test_a_failing_handler_keeps_the_event_waiting_and_does_not_block_others() -> None:
    def boom(event: OutboxEvent) -> None:
        raise RuntimeError("down")

    services.subscribe("bad", boom)
    seen: list[str] = []
    services.subscribe("good", lambda e: seen.append("ok"))
    bad = services.emit("bad")
    services.emit("good")

    assert services.publish_pending() == 1

    bad.refresh_from_db()
    assert bad.published_at is None
    assert bad.attempts == 1
    assert bad.last_error == "RuntimeError: down"
    assert seen == ["ok"]


def test_a_recovered_handler_delivers_on_the_next_run_and_clears_the_error() -> None:
    state = {"fail": True}

    def flaky(event: OutboxEvent) -> None:
        if state["fail"]:
            raise RuntimeError("down")

    services.subscribe("x", flaky)
    event = services.emit("x")
    services.publish_pending()
    state["fail"] = False

    assert services.publish_pending() == 1

    event.refresh_from_db()
    assert event.published_at is not None and event.last_error == "" and event.attempts == 2


def test_events_that_keep_failing_are_eventually_left_alone() -> None:
    def boom(event: OutboxEvent) -> None:
        raise RuntimeError("down")

    services.subscribe("bad", boom)
    event = services.emit("bad")
    for _ in range(services.MAX_ATTEMPTS + 3):
        services.publish_pending()
    event.refresh_from_db()
    assert event.attempts == services.MAX_ATTEMPTS


def test_the_background_task_delivers_events() -> None:
    services.emit("a")
    assert publish_pending_events() == 1
