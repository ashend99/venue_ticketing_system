"""Cancel and refund flows: staff actions, the site policy and the postponement offer."""

from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_online, policy_on
from venue_ticketing.booking import cancellation, codes, flows, showings
from venue_ticketing.booking.models import Order, OrderCode
from venue_ticketing.booking.services import BookingError
from venue_ticketing.catalog.models import Occurrence, Postponement
from venue_ticketing.core.models import TenantSettings, clean_cancellation_rules
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.payments.providers import FakeProvider, get_provider
from venue_ticketing.tenant_setup import services as setup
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


# ---- staff: cancel, refund, or both --------------------------------------------------------------


def test_cancel_and_refund_in_one_action() -> None:
    order, payment = paid_online(["A1", "A2"])
    staff = make_user("owner")
    items, saved = flows.staff_cancel(order.pk, ["A1"], staff, "buyer called", 5000)
    refunds.process_all(saved)
    assert [i.seat_key for i in items] == ["A1"]
    (refund,) = Refund.objects.all()
    assert refund.route == Refund.STAFF
    assert refund.status == Refund.SUCCEEDED
    assert refund.seat_keys == ["A1"]
    assert refund.requested_by == staff
    item = order.items.get(seat_key="A1")
    assert item.refunded_minor == 5000
    payment.refresh_from_db()
    assert payment.status == Payment.SUCCEEDED  # half was refunded, half is still paid


def test_the_cancellation_stands_when_the_refund_fails() -> None:
    order, _ = paid_online(["A1"])
    fake().fail_refund = True
    items, saved = flows.staff_cancel(order.pk, [], make_user("owner"), "", 5000)
    assert refunds.process_all(saved) == [Refund.FAILED]
    order.refresh_from_db()
    assert order.status == Order.CANCELLED
    assert Ticket.objects.filter(order_item__order=order, status="valid").count() == 0
    assert len(items) == 1


def test_cancelling_without_a_refund_makes_no_refund() -> None:
    order, _ = paid_online(["A1"])
    _, saved = flows.staff_cancel(order.pk, [], make_user("owner"), "", None)
    assert saved == []
    assert Refund.objects.count() == 0


def test_a_refund_on_its_own_cancels_nothing() -> None:
    order, _ = paid_online(["A1", "A2"])
    saved = flows.staff_refund(order.pk, 1234, ["A1"], make_user("owner"), "goodwill")
    refunds.process_all(saved)
    assert Ticket.objects.filter(order_item__order=order, status="valid").count() == 2
    order.refresh_from_db()
    assert order.status == Order.PAID
    assert order.items.get(seat_key="A1").refunded_minor == 1234


def test_the_default_amount_is_what_is_still_owed_for_the_seats() -> None:
    order, _ = paid_online(["A1", "B1"])  # 5000 + 3000
    assert flows.default_refund(order, ["A1"]) == 5000
    assert flows.default_refund(order, []) == 8000
    refunds.process_all(flows.staff_refund(order.pk, 2000, ["A1"], make_user("owner"), ""))
    assert flows.default_refund(order, ["A1"]) == 3000
    # Never more than the provider can still return.
    refunds.create_refunds(order.pk, 5000, Refund.STAFF)
    assert flows.default_refund(order, []) == 1000


def test_amounts_are_whole_units_that_add_up_exactly() -> None:
    occurrence = on_sale_occurrence(price_front=3333)
    order, _ = paid_online(["A1", "A2", "A3"], occurrence=occurrence)  # 9999
    first = flows.staff_refund(order.pk, 3333, ["A1"], make_user("owner"), "")
    second = flows.staff_refund(order.pk, 3333, ["A2"], make_user("owner"), "")
    third = flows.staff_refund(order.pk, 3333, ["A3"], make_user("owner"), "")
    assert sum(r.amount_minor for r in first + second + third) == 9999
    assert all(i.refunded_minor == 3333 for i in order.items.all())
    with pytest.raises(BookingError):
        flows.staff_refund(order.pk, 1, [], make_user("owner"), "")


# ---- the site cancellation policy ----------------------------------------------------------------


def hours_before(order: Order, hours: int) -> datetime:
    return order.occurrence.starts_at - timedelta(hours=hours)


def test_the_policy_is_off_by_default() -> None:
    order, _ = paid_online(["A1"])
    assert order.cancellation_rules is None
    quote = flows.site_cancel_quote(order)
    assert (quote.available, quote.reason) == (False, "not_offered")
    with pytest.raises(BookingError) as error:
        flows.start_buyer_request(order, OrderCode.CANCEL)
    assert error.value.code == "not_offered"


def test_the_refund_follows_the_window() -> None:
    policy_on()
    order, _ = paid_online(["A1"])  # 5000
    assert order.cancellation_rules == [
        {"hours_before": 72, "percent": 100},
        {"hours_before": 24, "percent": 50},
    ]
    full = flows.site_cancel_quote(order, hours_before(order, 100))
    half = flows.site_cancel_quote(order, hours_before(order, 30))
    late = flows.site_cancel_quote(order, hours_before(order, 10))
    assert (full.available, full.percent, full.refund_minor) == (True, 100, 5000)
    assert (half.available, half.percent, half.refund_minor) == (True, 50, 2500)
    assert (late.available, late.reason) == (False, "too_late")
    assert half.cutoff_at == order.occurrence.starts_at - timedelta(hours=24)
    assert late.cutoff_at == half.cutoff_at


def test_a_share_is_rounded_down_to_a_whole_unit() -> None:
    policy_on([{"hours_before": 0, "percent": 33}])
    occurrence = on_sale_occurrence(price_front=3333)
    order, _ = paid_online(["A1"], occurrence=occurrence)
    quote = flows.site_cancel_quote(order, hours_before(order, 5))
    assert quote.refund_minor == 3333 * 33 // 100 == 1099


def test_the_rules_at_purchase_stay_with_the_order() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    policy_on([{"hours_before": 0, "percent": 10}])
    quote = flows.site_cancel_quote(order, hours_before(order, 100))
    assert quote.percent == 100  # the new rules do not touch an older order
    newer, _ = paid_online(["A2"], who=2, occurrence=order.occurrence)
    assert flows.site_cancel_quote(newer, hours_before(order, 100)).percent == 10
    tenant = TenantSettings.load()
    tenant.site_cancellation_enabled = False
    tenant.save()
    assert flows.site_cancel_quote(order).reason == "not_offered"  # while the policy is off


@pytest.mark.parametrize(
    "case, reason",
    [("cancelled", "nothing_left"), ("postponed", "showing_changed"), ("used", "ticket_used")],
)
def test_the_site_policy_steps_aside(case: str, reason: str) -> None:
    policy_on()
    order, _ = paid_online(["A1", "A2"])
    if case == "cancelled":
        cancellation.cancel_items(order.pk, [], None, "staff")
    elif case == "postponed":
        Occurrence.objects.filter(pk=order.occurrence_id).update(status=Occurrence.POSTPONED)
    else:
        Ticket.objects.filter(order_item__order=order, seat_key="A1").update(status="used")
    order = Order.objects.select_related("occurrence").get(pk=order.pk)
    assert flows.site_cancel_quote(order, hours_before(order, 100)).reason == reason


def test_an_unpaid_order_cannot_use_the_site_policy() -> None:
    from tests.booking.helpers import pending_order

    policy_on()
    order, _ = pending_order(["A1"])
    assert flows.site_cancel_quote(order).reason == "not_paid"


def test_the_buyer_cancels_with_an_emailed_code() -> None:
    policy_on()
    order, payment = paid_online(["A1", "A2"])  # 10000
    now = hours_before(order, 100)
    code = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    quote = flows.buyer_cancel(order.pk, code, now)
    assert quote.refund_minor == 10000
    order.refresh_from_db()
    payment.refresh_from_db()
    assert order.status == Order.CANCELLED
    assert payment.status == Payment.REFUNDED
    (refund,) = Refund.objects.all()
    assert refund.route == Refund.SITE_POLICY
    assert order.items.first().cancel_cause == cancellation.CAUSE_BUYER  # type: ignore[union-attr]


def test_a_late_cancellation_gives_nothing_back_but_still_cancels() -> None:
    policy_on([{"hours_before": 0, "percent": 0}])
    order, _ = paid_online(["A1"])
    now = hours_before(order, 5)
    code = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    assert flows.buyer_cancel(order.pk, code, now).refund_minor == 0
    order.refresh_from_db()
    assert order.status == Order.CANCELLED
    assert Refund.objects.count() == 0


def test_a_wrong_or_used_or_old_code_does_not_cancel() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    now = hours_before(order, 100)
    code = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    wrong = "000000" if code != "000000" else "111111"
    with pytest.raises(BookingError) as error:
        flows.buyer_cancel(order.pk, wrong, now)
    assert error.value.code == "code_invalid"
    with pytest.raises(BookingError) as expired:
        flows.buyer_cancel(order.pk, code, now + timedelta(minutes=16))
    assert expired.value.code == "code_expired"
    flows.buyer_cancel(order.pk, code, now)
    with pytest.raises(BookingError) as reused:
        flows.buyer_cancel(order.pk, code, now)
    assert reused.value.code == "code_invalid"


def test_too_many_wrong_tries_lock_the_code() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    now = hours_before(order, 100)
    code = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(BookingError):
            flows.buyer_cancel(order.pk, wrong, now)
    with pytest.raises(BookingError) as error:
        flows.buyer_cancel(order.pk, code, now)  # even the right one is refused now
    assert error.value.code == "code_invalid"


def test_a_new_code_replaces_the_old_one() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    now = hours_before(order, 100)
    first = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    second = flows.start_buyer_request(order, OrderCode.CANCEL, now)
    if first != second:
        with pytest.raises(BookingError):
            flows.buyer_cancel(order.pk, first, now)
    flows.buyer_cancel(order.pk, second, now)


def test_a_code_for_one_purpose_does_not_confirm_another() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    now = hours_before(order, 100)
    code = codes.issue_code(order, OrderCode.POSTPONEMENT_REFUND, now)
    with pytest.raises(BookingError):
        flows.buyer_cancel(order.pk, code, now)


def test_the_buyer_cannot_cancel_if_the_window_closes_before_the_code() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    edge = hours_before(order, 24)  # the end of the half-refund window
    code = flows.start_buyer_request(order, OrderCode.CANCEL, edge - timedelta(minutes=5))
    with pytest.raises(BookingError) as error:
        flows.buyer_cancel(order.pk, code, edge + timedelta(minutes=5))
    assert error.value.code == "too_late"


# ---- the postponement refund offer ---------------------------------------------------------------


def postpone_with_offer(order: Order, percent: int = 100, days: int = 5) -> Postponement:
    return showings.announce_postponement(
        order.occurrence_id,
        make_user("owner"),
        Postponement.KEEP_REFUND,
        refund_until=datetime.now(UTC) + timedelta(days=days),
        refund_percent=percent,
    )


def test_a_buyer_takes_the_offered_refund_once() -> None:
    order, payment = paid_online(["A1", "A2"])  # 10000
    postpone_with_offer(order, 80)
    order = Order.objects.select_related("occurrence").get(pk=order.pk)
    offer = flows.postponement_offer(order)
    assert offer is not None
    assert (offer["percent"], offer["refund_minor"]) == (80, 8000)
    code = flows.start_buyer_request(order, OrderCode.POSTPONEMENT_REFUND)
    flows.buyer_postponement_refund(order.pk, code)
    (refund,) = Refund.objects.all()
    assert (refund.route, refund.amount_minor, refund.status) == (
        Refund.POSTPONEMENT_OFFER,
        8000,
        Refund.SUCCEEDED,
    )
    order.refresh_from_db()
    assert order.status == Order.CANCELLED
    # Asking again finds nothing on offer, so the buyer is paid once.
    with pytest.raises(BookingError) as error:
        flows.start_buyer_request(order, OrderCode.POSTPONEMENT_REFUND)
    assert error.value.code == "refund_not_available"
    payment.refresh_from_db()
    assert Refund.objects.count() == 1


def test_the_offer_works_only_inside_the_window() -> None:
    order, _ = paid_online(["A1"])
    postpone_with_offer(order, days=2)
    order = Order.objects.select_related("occurrence").get(pk=order.pk)
    until = order.occurrence.postponements.get().refund_until
    assert until is not None
    code = flows.start_buyer_request(
        order, OrderCode.POSTPONEMENT_REFUND, until - timedelta(minutes=5)
    )
    after = until + timedelta(minutes=5)
    assert flows.postponement_offer(order, after) is None
    with pytest.raises(BookingError) as error:
        flows.buyer_postponement_refund(order.pk, code, after)
    assert error.value.code == "refund_not_available"


def test_no_offer_without_the_refund_option_or_after_use() -> None:
    order, _ = paid_online(["A1", "A2"])
    showings.announce_postponement(order.occurrence_id, make_user("owner"), Postponement.KEEP)
    order = Order.objects.select_related("occurrence").get(pk=order.pk)
    assert flows.postponement_offer(order) is None
    postpone_with_offer(order)
    Ticket.objects.filter(order_item__order=order, seat_key="A1").update(status="used")
    assert flows.postponement_offer(order) is None


def test_a_wrong_code_does_not_take_the_refund() -> None:
    order, _ = paid_online(["A1"])
    postpone_with_offer(order)
    order = Order.objects.select_related("occurrence").get(pk=order.pk)
    code = flows.start_buyer_request(order, OrderCode.POSTPONEMENT_REFUND)
    with pytest.raises(BookingError):
        flows.buyer_postponement_refund(order.pk, "999999" if code != "999999" else "888888")
    assert Refund.objects.count() == 0


# ---- the setting itself --------------------------------------------------------------------------


def test_cancellation_rules_are_checked_and_sorted() -> None:
    cleaned = clean_cancellation_rules(
        [{"hours_before": 24, "percent": 50}, {"hours_before": 72, "percent": 100}]
    )
    assert [r["hours_before"] for r in cleaned] == [72, 24]
    bad = [
        "text",
        ["text"],
        [{"hours_before": -1, "percent": 10}],
        [{"hours_before": 5, "percent": 101}],
        [{"hours_before": "5", "percent": 10}],
        [{"hours_before": True, "percent": 10}],
        [{"hours_before": 5, "percent": 10}, {"hours_before": 5, "percent": 20}],
    ]
    for rules in bad:
        with pytest.raises(ValueError):
            clean_cancellation_rules(rules)


def test_the_owner_can_turn_the_policy_on_with_windows() -> None:
    owner = make_user("owner")
    with pytest.raises(setup.SetupError):
        setup.update_settings(owner, {"site_cancellation_enabled": True})
    with pytest.raises(setup.SetupError):
        setup.update_settings(owner, {"site_cancellation_rules": [{"hours_before": 1}]})
    saved = setup.update_settings(
        owner,
        {
            "site_cancellation_enabled": True,
            "site_cancellation_rules": [{"hours_before": 48, "percent": 100}],
        },
    )
    assert saved.site_cancellation_enabled
    saved.clean()
    bad = TenantSettings.load()
    bad.site_cancellation_rules = "nonsense"
    with pytest.raises(ValidationError):
        bad.clean()


def test_staff_orders_still_work_when_codes_email_is_sent() -> None:
    policy_on()
    order, _ = paid_online(["A1"])
    mail.outbox.clear()
    from venue_ticketing.booking import emails

    emails.send_code(order, OrderCode.CANCEL, "123456")
    emails.send_code(order, OrderCode.POSTPONEMENT_REFUND, "654321")
    assert "cancel your order" in mail.outbox[0].body
    assert "take your refund" in mail.outbox[1].body
