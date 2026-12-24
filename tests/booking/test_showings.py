"""Cancelling and postponing showings: batches, resuming, notices and the call list."""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core import mail

from tests.accounts.factories import make_user
from tests.booking.helpers import guest, on_sale_occurrence, paid_online, pending_order
from tests.catalog.helpers import make_occurrence
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import services, showings, tasks
from venue_ticketing.booking.models import Hold, Order, PostponementNotice
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog import services as catalog
from venue_ticketing.catalog.models import Event, Occurrence, OccurrenceSeat, Postponement
from venue_ticketing.catalog.views import occurrence_data
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.payments.providers import FakeProvider, get_provider
from venue_ticketing.tickets.models import Ticket

pytestmark = pytest.mark.django_db


def fake() -> FakeProvider:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    return provider


@pytest.fixture(autouse=True)
def reset_fake() -> None:
    fake().fail_refund = False
    fake().refunds_made = {}
    fake().refund_calls_paid = 0


def three_orders(occurrence: Occurrence) -> list[Order]:
    """Three paid orders (A1, A2, B1) for one showing."""
    return [
        paid_online(keys, who=who, occurrence=occurrence)[0]
        for who, keys in enumerate((["A1"], ["A2"], ["B1"]), start=1)
    ]


def owner() -> object:
    return make_user("owner")


def second_showing(first: Occurrence) -> Occurrence:
    """Another published showing of the same event, later, so the room is not clashing."""
    return catalog.publish_occurrence(
        make_occurrence(
            first.event,
            start=datetime.now(UTC) + timedelta(days=20),
            layout=first.layout,
            public_sales_open_at=datetime.now(UTC) - timedelta(days=1),
        )
    )


def later(days: int = 30, hours: int = 2) -> tuple[datetime, datetime]:
    start = datetime.now(UTC) + timedelta(days=days)
    return start, start + timedelta(hours=hours)


# ---- cancelling ----------------------------------------------------------------------------------


def test_cancelling_a_showing_stops_sales_and_releases_holds_and_unpaid_orders() -> None:
    occurrence = on_sale_occurrence()
    holding = services.create_hold(guest(5), occurrence.pk, ["B2"])
    unpaid, _ = pending_order(["B3"], 6, occurrence)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"), "storm")
    occurrence.refresh_from_db()
    unpaid.refresh_from_db()
    holding.refresh_from_db()
    assert occurrence.status == Occurrence.CANCELLED
    assert catalog.sale_status(occurrence) == "cancelled"
    assert unpaid.status == Order.EXPIRED
    assert holding.status == Hold.RELEASED
    assert not OccurrenceSeat.objects.filter(
        occurrence=occurrence, status=OccurrenceSeat.HELD
    ).exists()
    with pytest.raises(BookingError):
        services.create_hold(guest(7), occurrence.pk, ["A1"])
    assert OutboxEvent.objects.filter(type="occurrence.cancelled").count() == 1


def test_cancelling_twice_cancels_once() -> None:
    occurrence = on_sale_occurrence()
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    assert AuditEntry.objects.filter(action="occurrence.cancelled").count() == 1


def test_a_draft_cannot_be_cancelled() -> None:
    occurrence = on_sale_occurrence()
    draft = make_occurrence(
        occurrence.event, start=datetime.now(UTC) + timedelta(days=50), layout=occurrence.layout
    )
    with pytest.raises(BookingError) as error:
        showings.cancel_occurrence(draft.pk, make_user("owner"))
    assert error.value.code == "not_published"
    with pytest.raises(BookingError) as missing:
        showings.cancel_occurrence(draft.pk.__class__(int=1), make_user("owner"))
    assert missing.value.code == "not_found"


def test_cancelling_an_event_cancels_each_live_showing() -> None:
    first = on_sale_occurrence()
    event: Event = first.event
    second = catalog.publish_occurrence(
        make_occurrence(
            event,
            start=datetime.now(UTC) + timedelta(days=40),
            layout=first.layout,
            public_sales_open_at=datetime.now(UTC) - timedelta(days=1),
        ),
    )
    ids = showings.cancel_event(event.pk, make_user("owner"), "closing")
    assert sorted(ids) == sorted([first.pk, second.pk])
    assert set(Occurrence.objects.filter(event=event).values_list("status", flat=True)) == {
        Occurrence.CANCELLED
    }


def test_orders_are_cancelled_in_batches_that_can_resume() -> None:
    occurrence = on_sale_occurrence()
    orders = three_orders(occurrence)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    mail.outbox.clear()
    assert showings.progress(occurrence.pk) == {"total": 3, "remaining": 3}
    assert showings.cancel_batch(occurrence.pk, limit=1) == 2
    assert showings.progress(occurrence.pk) == {"total": 3, "remaining": 2}
    assert showings.unfinished_work()["cancelled"] == [occurrence.pk]
    assert showings.cancel_batch(occurrence.pk, limit=5) == 0  # the rest, none repeated
    assert showings.cancel_batch(occurrence.pk) == 0
    assert len(mail.outbox) == 3  # one email each, none twice
    assert {o.status for o in Order.objects.filter(pk__in=[o.pk for o in orders])} == {
        Order.CANCELLED
    }
    assert AuditEntry.objects.filter(action="order.cancelled").count() == 3
    assert Ticket.objects.filter(status="valid").count() == 0
    assert showings.unfinished_work()["cancelled"] == []


def test_a_cancellation_interrupted_halfway_resumes_without_refunding_anyone_twice() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    admin = make_user("owner")
    showings.cancel_occurrence(occurrence.pk, admin)
    showings.cancel_batch(occurrence.pk, limit=2)  # the "crash": one order still waiting
    assert showings.refund_showing(occurrence.pk, admin) == 2
    showings.run_cancellation(occurrence.pk)
    assert showings.refund_showing(occurrence.pk, admin) == 1
    assert showings.refund_showing(occurrence.pk, admin) == 0
    assert Refund.objects.filter(status=Refund.SUCCEEDED).count() == 3
    assert sum(r.amount_minor for r in Refund.objects.all()) == 5000 + 5000 + 3000
    assert fake().refund_calls_paid == 3
    assert Payment.objects.filter(status=Payment.REFUNDED).count() == 3


def test_refunding_a_cancelled_showing_is_a_separate_action() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    showings.run_cancellation(occurrence.pk)
    assert Refund.objects.count() == 0  # cancelling alone moves no money
    fake().fail_refund = True
    assert showings.refund_showing(occurrence.pk, make_user("owner")) == 3
    assert Refund.objects.filter(status=Refund.FAILED).count() == 3
    assert showings.refund_showing(occurrence.pk, make_user("owner")) == 0  # already saved


def test_free_orders_are_cancelled_without_a_refund() -> None:
    occurrence = on_sale_occurrence(price_front=0, price_back=0)
    order, _ = pending_order(["A1"], 1, occurrence)
    services.finalise_paid_order(order.pk)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    showings.run_cancellation(occurrence.pk)
    assert showings.refund_showing(occurrence.pk, make_user("owner")) == 0


def test_orders_cancelled_by_hand_are_not_part_of_a_showing_refund() -> None:
    occurrence = on_sale_occurrence()
    first, _ = paid_online(["A1"], 1, occurrence)
    paid_online(["A2"], 2, occurrence)
    from venue_ticketing.booking import cancellation

    cancellation.cancel_items(first.pk, [], None, cancellation.CAUSE_STAFF, "no refund wanted")
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    showings.run_cancellation(occurrence.pk)
    assert showings.refund_showing(occurrence.pk, make_user("owner")) == 1


# ---- postponing ----------------------------------------------------------------------------------


def test_keeping_tickets_keeps_the_showing_its_id_seats_and_tickets() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_online(["A1"], 1, occurrence)
    ticket = Ticket.objects.get(order_item__order=order)
    Occurrence.objects.filter(pk=occurrence.pk).update(
        staff_sales_open_at=occurrence.public_sales_open_at - timedelta(days=1)
    )
    start, end = later(45)
    plan = showings.announce_postponement(
        occurrence.pk, make_user("owner"), Postponement.KEEP, start, end, message="Sorry!"
    )
    occurrence.refresh_from_db()
    ticket.refresh_from_db()
    assert occurrence.status == Occurrence.PUBLISHED  # a known date puts it back on sale
    assert occurrence.starts_at == start
    assert occurrence.busy_until is not None
    assert plan.old_starts_at != start
    assert ticket.status == Ticket.VALID
    assert ticket.occurrence_id == occurrence.pk
    assert OccurrenceSeat.objects.get(occurrence=occurrence, seat__seat_key="A1").status == "sold"
    assert Order.objects.get(pk=order.pk).status == Order.PAID
    assert OutboxEvent.objects.filter(type="occurrence.postponed").count() == 1
    assert AuditEntry.objects.filter(action="occurrence.postponed").count() == 1
    # Sales times keep their distance from the start, so sales open again nearer the new date.
    assert catalog.sale_status(occurrence) == "coming_soon"
    assert occurrence.public_sales_open_at == start - timedelta(days=11)
    assert occurrence.sales_close_at == start
    assert occurrence.staff_sales_open_at == start - timedelta(days=12)
    shown = occurrence_data(occurrence)
    assert "postponement" not in shown  # only a postponed date shows the notice


def test_a_date_to_be_announced_keeps_sales_stopped_and_the_room_free() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    showings.announce_postponement(
        occurrence.pk, make_user("owner"), Postponement.KEEP, message="Soon"
    )
    occurrence.refresh_from_db()
    assert occurrence_data(occurrence)["postponement"] == {"new_starts_at": None, "message": "Soon"}
    assert occurrence.status == Occurrence.POSTPONED
    assert catalog.sale_status(occurrence) == "postponed"
    with pytest.raises(BookingError):
        services.create_hold(guest(9), occurrence.pk, ["B1"])
    # It no longer takes its room: another showing can be published in the same slot.
    rival = make_occurrence(
        occurrence.event,
        start=occurrence.starts_at,
        layout=occurrence.layout,
        public_sales_open_at=datetime.now(UTC) - timedelta(days=1),
    )
    assert catalog.publish_occurrence(rival).status == Occurrence.PUBLISHED
    problems = catalog.publish_problems(occurrence)
    assert [p.code for p in problems] == ["postponed"]
    with pytest.raises(catalog.CatalogError):
        catalog.publish_occurrence(occurrence)


def test_the_new_date_keeps_the_tickets_and_resumes_sales() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_online(["A1"], 1, occurrence)
    showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    start, end = later(60)
    plan = showings.set_new_date(occurrence.pk, make_user("owner"), start, end)
    occurrence.refresh_from_db()
    assert plan.new_starts_at == start
    assert occurrence.status == Occurrence.PUBLISHED
    assert occurrence.pk == plan.occurrence_id
    assert Ticket.objects.get(order_item__order=order).status == Ticket.VALID
    assert PostponementNotice.objects.filter(kind=PostponementNotice.DATE_SET).count() == 1
    with pytest.raises(BookingError) as error:
        showings.set_new_date(occurrence.pk, make_user("owner"), start, end)
    assert error.value.code == "not_postponed"


def test_a_new_date_in_use_is_refused_and_changes_nothing() -> None:
    occurrence = on_sale_occurrence()
    taken_start = datetime.now(UTC) + timedelta(days=25)
    rival = make_occurrence(
        occurrence.event,
        start=taken_start,
        layout=occurrence.layout,
        public_sales_open_at=datetime.now(UTC) - timedelta(days=1),
    )
    catalog.publish_occurrence(rival)
    with pytest.raises(BookingError) as error:
        showings.announce_postponement(
            occurrence.pk,
            make_user("owner"),
            Postponement.KEEP,
            taken_start + timedelta(minutes=30),
            taken_start + timedelta(hours=3),
        )
    assert error.value.code == "room_busy"
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PUBLISHED  # the whole announcement rolled back
    assert not Postponement.objects.exists()
    # The same check applies when a date is set later.
    showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    with pytest.raises(BookingError) as again:
        showings.set_new_date(
            occurrence.pk,
            make_user("owner"),
            taken_start + timedelta(minutes=30),
            taken_start + timedelta(hours=3),
        )
    assert again.value.code == "room_busy"
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.POSTPONED


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"option": "nonsense"}, "option_invalid"),
        ({"new_starts_at": datetime.now(UTC) + timedelta(days=5)}, "dates_invalid"),
        (
            {
                "new_starts_at": datetime.now(UTC) + timedelta(days=5),
                "new_ends_at": datetime.now(UTC) + timedelta(days=4),
            },
            "dates_invalid",
        ),
        (
            {
                "new_starts_at": datetime.now(UTC) - timedelta(days=5),
                "new_ends_at": datetime.now(UTC) - timedelta(days=4),
            },
            "dates_invalid",
        ),
        ({"option": "keep_refund"}, "refund_window_required"),
        (
            {"option": "keep_refund", "refund_until": datetime.now(UTC) - timedelta(days=1)},
            "refund_window_required",
        ),
        (
            {
                "option": "keep_refund",
                "refund_until": datetime.now(UTC) + timedelta(days=1),
                "refund_percent": 0,
            },
            "refund_percent_invalid",
        ),
    ],
)
def test_a_bad_postponement_plan_is_refused(kwargs: dict, code: str) -> None:
    occurrence = on_sale_occurrence()
    kwargs.setdefault("option", Postponement.KEEP)
    with pytest.raises(BookingError) as error:
        showings.announce_postponement(occurrence.pk, make_user("owner"), **kwargs)
    assert error.value.code == code
    assert Occurrence.objects.get(pk=occurrence.pk).status == Occurrence.PUBLISHED


def test_only_a_showing_on_sale_can_be_postponed() -> None:
    occurrence = on_sale_occurrence()
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    with pytest.raises(BookingError) as error:
        showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    assert error.value.code == "not_postponable"


def test_a_postponed_showing_can_be_postponed_again_and_every_plan_is_kept() -> None:
    occurrence = on_sale_occurrence()
    admin = make_user("owner")
    showings.announce_postponement(occurrence.pk, admin, Postponement.KEEP)
    start, end = later(60)
    # The plans are listed newest first by creation time, and the Windows clock can tick too
    # slowly to tell three quick plans apart, so each one waits for a new tick.
    time.sleep(0.05)
    showings.announce_postponement(occurrence.pk, admin, Postponement.KEEP, start, end)
    assert Postponement.objects.filter(occurrence=occurrence).count() == 2
    again = later(90)
    time.sleep(0.05)
    showings.announce_postponement(occurrence.pk, admin, Postponement.KEEP, *again)
    plans = list(occurrence.postponements.all())
    assert [p.new_starts_at for p in plans] == [again[0], start, None]
    assert plans[0].old_starts_at == start


def test_pausing_and_resuming_a_postponed_showing_is_refused() -> None:
    occurrence = on_sale_occurrence()
    showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    with pytest.raises(catalog.CatalogError):
        catalog.set_paused(occurrence, True)


def test_postponing_releases_holds_and_unpaid_orders() -> None:
    occurrence = on_sale_occurrence()
    services.create_hold(guest(5), occurrence.pk, ["B2"])
    unpaid, _ = pending_order(["B3"], 6, occurrence)
    showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    unpaid.refresh_from_db()
    assert unpaid.status == Order.EXPIRED
    assert not Hold.objects.filter(status=Hold.ACTIVE).exists()
    # A payment that arrives afterwards is refunded, not sold.
    assert services.finalise_paid_order(unpaid.pk) == services.SEATS_GONE


def test_start_over_cancels_and_refunds_everyone_in_batches() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    start, end = later(45)
    plan = showings.announce_postponement(
        occurrence.pk, make_user("owner"), Postponement.START_OVER, start, end
    )
    # The announcement itself changed no order: batches do that, and can be resumed.
    assert showings.progress(occurrence.pk, plan) == {"total": 3, "remaining": 3}
    assert showings.unfinished_work()["start_overs"] == [plan.pk]
    assert showings.cancel_batch(occurrence.pk, plan, limit=1) == 2
    assert showings.run_cancellation(occurrence.pk, plan) == 0
    assert Refund.objects.filter(status=Refund.SUCCEEDED).count() == 3
    assert sum(r.amount_minor for r in Refund.objects.all()) == 13000
    assert showings.unfinished_work()["start_overs"] == []
    assert all(
        s == OccurrenceSeat.AVAILABLE
        for s in OccurrenceSeat.objects.filter(occurrence=occurrence).values_list(
            "status", flat=True
        )
    )


def test_start_over_leaves_buyers_for_the_new_date_alone() -> None:
    occurrence = on_sale_occurrence()
    old, _ = paid_online(["A1"], 1, occurrence)
    start, end = later(45)
    plan = showings.announce_postponement(
        occurrence.pk, make_user("owner"), Postponement.START_OVER, start, end
    )
    # Sales resumed at once for the new date, and someone bought a seat before the batch ran.
    occurrence.refresh_from_db()
    assert occurrence.status == Occurrence.PUBLISHED
    showings.run_cancellation(occurrence.pk, plan)
    Occurrence.objects.filter(pk=occurrence.pk).update(
        public_sales_open_at=datetime.now(UTC) - timedelta(days=1)
    )
    fresh, _ = paid_online(["B1"], 2, occurrence)
    Order.objects.filter(pk=fresh.pk).update(paid_at=plan.created_at + timedelta(minutes=1))
    assert showings.orders_remaining(occurrence.pk, plan) == 0
    old.refresh_from_db()
    fresh.refresh_from_db()
    assert old.status == Order.CANCELLED
    assert fresh.status == Order.PAID


def test_start_over_with_a_free_order_refunds_nothing() -> None:
    occurrence = on_sale_occurrence(price_front=0, price_back=0)
    order, _ = pending_order(["A1"], 1, occurrence)
    services.finalise_paid_order(order.pk)
    plan = showings.announce_postponement(
        occurrence.pk, make_user("owner"), Postponement.START_OVER
    )
    showings.run_cancellation(occurrence.pk, plan)
    assert Order.objects.get(pk=order.pk).status == Order.CANCELLED
    assert Refund.objects.count() == 0


# ---- telling buyers ------------------------------------------------------------------------------


def test_every_buyer_is_emailed_once_even_if_the_run_stops_halfway() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    plan = showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    assert PostponementNotice.objects.filter(postponement=plan).count() == 3
    mail.outbox.clear()
    assert showings.send_notices(plan.pk, limit=2) == 2  # stopped halfway
    assert showings.send_notices(plan.pk) == 1  # carries on with the one left
    assert showings.send_notices(plan.pk) == 0  # nothing is sent again
    assert len(mail.outbox) == 3
    assert len({m.to[0] for m in mail.outbox}) == 1  # all three orders use one buyer address


def test_the_email_says_what_happens_to_the_tickets() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    admin = make_user("owner")
    texts = {}
    for option in (Postponement.KEEP, Postponement.KEEP_REFUND, Postponement.START_OVER):
        mail.outbox.clear()
        extra: dict[str, Any] = (
            {"refund_until": datetime.now(UTC) + timedelta(days=3), "refund_percent": 70}
            if option == Postponement.KEEP_REFUND
            else {}
        )
        plan = showings.announce_postponement(occurrence.pk, admin, option, message="Hi", **extra)
        showings.send_notices(plan.pk)
        texts[option] = mail.outbox[0].body
    assert "stay valid for the new date" in texts[Postponement.KEEP]
    assert "70%" in texts[Postponement.KEEP_REFUND]
    assert "refunded in full" in texts[Postponement.START_OVER]
    assert "not known yet" in texts[Postponement.KEEP]
    start, end = later(80)
    plan = showings.set_new_date(occurrence.pk, admin, start, end)
    mail.outbox.clear()
    assert showings.send_notices(plan.pk, "date_set") == 1
    assert "The new date and time" in mail.outbox[0].body


def test_a_failed_email_puts_the_buyer_on_the_call_list(monkeypatch: pytest.MonkeyPatch) -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_online(["A1"], 1, occurrence)
    plan = showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)

    def refuse(notice: PostponementNotice) -> None:
        raise OSError("mailbox full")

    monkeypatch.setattr("venue_ticketing.booking.emails.notify_postponed", refuse)
    assert showings.send_notices(plan.pk) == 0
    assert showings.send_notices(plan.pk) == 0  # a failed one is not retried by the batch
    (row,) = showings.call_list(occurrence.pk)
    assert row["reference"] == order.reference
    assert row["email"] == "buyer@example.com"
    assert row["kind"] == "announced"


def test_the_background_job_picks_up_unfinished_work() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    other = second_showing(occurrence)
    paid_online(["A1"], 4, other)
    plan = showings.announce_postponement(
        other.pk, make_user("owner"), Postponement.START_OVER, *later(40)
    )
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    mail.outbox.clear()
    work = tasks.resume_showing_jobs()
    assert work == {"cancelled": 1, "start_overs": 1, "notices": 1}
    assert tasks.resume_showing_jobs() == {"cancelled": 0, "start_overs": 0, "notices": 0}
    assert Order.objects.filter(status=Order.CANCELLED).count() == 4
    assert PostponementNotice.objects.filter(postponement=plan, sent_at__isnull=False).count() == 1


def test_the_two_background_tasks_run_their_work() -> None:
    occurrence = on_sale_occurrence()
    three_orders(occurrence)
    showings.cancel_occurrence(occurrence.pk, make_user("owner"))
    assert tasks.run_cancellation(str(occurrence.pk)) == 0
    other = second_showing(occurrence)
    paid_online(["A1"], 5, other)
    plan = showings.announce_postponement(other.pk, make_user("owner"), Postponement.KEEP)
    assert tasks.send_postponement_notices(str(plan.pk)) == 1
    assert tasks.run_cancellation(str(other.pk), str(plan.pk)) == 0


def test_a_new_date_before_sales_open_is_refused() -> None:
    occurrence = on_sale_occurrence()
    catalog.set_sales_opening(None, occurrence.event, datetime.now(UTC) + timedelta(days=5))
    showings.announce_postponement(occurrence.pk, make_user("owner"), Postponement.KEEP)
    start, end = later(2)

    with pytest.raises(BookingError) as error:
        showings.set_new_date(occurrence.pk, make_user("owner"), start, end)

    assert error.value.code == "sales_times"
