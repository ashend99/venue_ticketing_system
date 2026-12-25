"""Staff corrections: email and seat changes, with the price rules."""

from datetime import timedelta

import pytest
from django.core import mail

from tests.accounts.factories import make_user
from tests.booking.helpers import guest, on_sale_occurrence, paid_order
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import corrections, emails, services, tasks
from venue_ticketing.booking.models import Order, SeatChange
from venue_ticketing.catalog.models import OccurrenceSeat
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import services as payments
from venue_ticketing.payments.models import Payment
from venue_ticketing.payments.providers import FakeProvider, get_provider
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.services import valid_ticket_for
from venue_ticketing.venues.models import Seat

pytestmark = pytest.mark.django_db


def staff():  # type: ignore[no-untyped-def]
    return make_user("manager")


def mode(value: str) -> None:
    settings = TenantSettings.load()
    settings.price_difference_mode = value
    settings.save()


def seat_row(order: Order, key: str) -> OccurrenceSeat:
    return OccurrenceSeat.objects.get(occurrence=order.occurrence, seat__seat_key=key)


def one_order(key: str = "A1"):  # type: ignore[no-untyped-def]
    order, token = paid_order([key])
    return order, token, order.items.get()


# ---- email ------------------------------------------------------------------------------------


def test_correcting_the_email_voids_old_codes_and_issues_new_ones() -> None:
    order, old_token = paid_order()
    old_codes = list(Ticket.objects.values_list("token", flat=True))
    order, old_email, token = corrections.correct_email(order.pk, " New@Example.com ", staff())
    assert old_email == "buyer@example.com"
    order.refresh_from_db()
    assert order.contact is not None
    assert order.contact.email == "new@example.com"
    assert order.guest_id is None
    for code in old_codes:
        assert valid_ticket_for(code) is None
    new_codes = list(Ticket.objects.filter(status=Ticket.VALID).values_list("token", flat=True))
    assert len(new_codes) == 2
    assert all(valid_ticket_for(code) for code in new_codes)
    assert order.link_token_hash == services.hash_token(token)
    assert order.link_token_hash != services.hash_token(old_token)


def test_the_old_order_link_stops_working_after_a_correction(settings) -> None:  # type: ignore[no-untyped-def]
    from tests.booking.helpers import api

    order, old_token = paid_order()
    _, _, new_token = corrections.correct_email(order.pk, "new@example.com", staff())
    assert api().get(f"/api/v1/orders/{order.pk}?token={old_token}").status_code == 404
    assert api().get(f"/api/v1/orders/{order.pk}?token={new_token}").status_code == 200


def test_a_correction_is_audited_and_notifies_both_addresses() -> None:
    order, _ = paid_order()
    user = staff()
    order, old_email, _ = corrections.correct_email(order.pk, "new@example.com", user)
    entry = AuditEntry.objects.get(action="order.email_corrected")
    assert entry.actor == user
    assert entry.details == {"from": "buyer@example.com", "to": "new@example.com"}
    mail.outbox.clear()
    emails.notify_email_corrected(order, old_email)
    recipients = {tuple(m.to) for m in mail.outbox}
    assert recipients == {("new@example.com",), ("buyer@example.com",)}
    assert emails.order_link(order) in mail.outbox[0].body


def test_a_correction_needs_a_different_email_and_a_paid_order() -> None:
    order, _ = paid_order()
    with pytest.raises(services.BookingError) as same:
        corrections.correct_email(order.pk, "Buyer@example.com", staff())
    assert same.value.code == "same_email"
    from tests.booking.helpers import pending_order

    unpaid, _ = pending_order(occurrence=order.occurrence, keys=["B1"], who=2)
    with pytest.raises(services.BookingError) as error:
        corrections.correct_email(unpaid.pk, "x@example.com", staff())
    assert error.value.code == "order_not_paid"


# ---- seat change: swap ------------------------------------------------------------------------


def test_a_same_price_change_swaps_in_one_step() -> None:
    order, _, item = one_order("A1")
    old_token = item.tickets.get().token
    change = corrections.start_seat_change(order.pk, "A1", "A3", staff())
    item.refresh_from_db()
    assert change.status == SeatChange.DONE
    assert change.settlement == SeatChange.NONE
    assert item.seat_key == "A3"
    assert seat_row(order, "A1").status == OccurrenceSeat.AVAILABLE
    assert seat_row(order, "A3").status == OccurrenceSeat.SOLD
    assert valid_ticket_for(old_token) is None
    new_ticket = item.tickets.get(status=Ticket.VALID)
    assert new_ticket.seat_key == "A3"
    assert valid_ticket_for(new_ticket.token) == new_ticket
    assert AuditEntry.objects.filter(action="order.seat_changed").count() == 1


def test_a_failed_swap_changes_nothing() -> None:
    order, _, item = one_order("A1")
    services.create_hold(guest(2), order.occurrence_id, ["A3"])
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "A1", "A3", staff())
    assert error.value.seat_keys == ["A3"]
    item.refresh_from_db()
    assert item.seat_key == "A1"
    assert item.tickets.get().status == Ticket.VALID
    assert seat_row(order, "A1").status == OccurrenceSeat.SOLD
    assert not SeatChange.objects.exists()
    assert not AuditEntry.objects.filter(action="order.seat_changed").exists()


def test_bad_requests_change_nothing() -> None:
    order, _, item = one_order("A1")
    user = staff()
    cases = [
        ("Z9", "A3", "seat_not_in_order"),
        ("A1", "A1", "same_seat"),
        ("A1", "Q9", "seat_unavailable"),
    ]
    for old, new, code in cases:
        with pytest.raises(services.BookingError) as error:
            corrections.start_seat_change(order.pk, old, new, user)
        assert error.value.code == code
    Seat.objects.filter(seat_key="A3").update(service_status=Seat.OUT_OF_SERVICE)
    with pytest.raises(services.BookingError):
        corrections.start_seat_change(order.pk, "A1", "A3", user)
    OccurrenceSeat.objects.filter(seat__seat_key="A2").update(status=OccurrenceSeat.BLOCKED)
    with pytest.raises(services.BookingError):
        corrections.start_seat_change(order.pk, "A1", "A2", user)
    item.refresh_from_db()
    assert item.seat_key == "A1"


def test_a_used_or_cancelled_ticket_cannot_be_changed() -> None:
    order, _, _item = one_order("A1")
    Ticket.objects.update(status=Ticket.USED)
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "A1", "A3", staff())
    assert error.value.code == "ticket_not_valid"


def test_an_unpaid_order_cannot_have_a_seat_change() -> None:
    from tests.booking.helpers import pending_order

    order, _ = pending_order()
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "A1", "A3", staff())
    assert error.value.code == "order_not_paid"


def test_two_staff_changing_into_one_seat_leave_one_success() -> None:
    occurrence = on_sale_occurrence()
    first, _ = paid_order(["A1"], 1, occurrence)
    second, _ = paid_order(["A2"], 2, occurrence)
    corrections.start_seat_change(first.pk, "A1", "A3", staff())
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(second.pk, "A2", "A3", staff())
    assert error.value.code == "seat_unavailable"
    assert second.items.get().seat_key == "A2"


# ---- price rules ------------------------------------------------------------------------------


def test_a_cheaper_seat_leaves_a_refund_for_a_separate_action() -> None:
    order, _, item = one_order("A1")
    change = corrections.start_seat_change(order.pk, "A1", "B1", staff())
    order.refresh_from_db()
    assert change.difference_minor == -2000
    assert change.settlement == SeatChange.REFUND_DUE
    assert order.total_minor == 5000  # no money moved
    item.refresh_from_db()
    assert item.price_minor == 3000


def test_at_the_desk_a_higher_price_needs_a_reference() -> None:
    order, _, item = one_order("B1")
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "B1", "A1", staff())
    assert error.value.code == "reference_required"
    item.refresh_from_db()
    assert item.seat_key == "B1"
    change = corrections.start_seat_change(order.pk, "B1", "A1", staff(), "desk", " CASH-17 ")
    order.refresh_from_db()
    assert change.settlement == SeatChange.DESK
    assert change.reference == "CASH-17"
    assert order.total_minor == 5000


def test_at_the_desk_a_payment_link_is_not_offered() -> None:
    order, _, _ = one_order("B1")
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "B1", "A1", staff(), "link")
    assert error.value.code == "settlement_not_allowed"


def test_a_higher_price_can_be_waived_and_the_total_stays() -> None:
    order, _, _ = one_order("B1")
    change = corrections.start_seat_change(order.pk, "B1", "A1", staff(), "waive")
    order.refresh_from_db()
    assert change.settlement == SeatChange.WAIVED
    assert order.total_minor == 3000


def test_with_both_settings_staff_must_choose() -> None:
    mode("both")
    order, _, _ = one_order("B1")
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "B1", "A1", staff())
    assert error.value.code == "settlement_required"
    change = corrections.start_seat_change(order.pk, "B1", "A1", staff(), "desk", "CARD-1")
    assert change.settlement == SeatChange.DESK


def test_with_payment_link_only_the_desk_is_not_offered() -> None:
    mode("link")
    order, _, _ = one_order("B1")
    with pytest.raises(services.BookingError) as error:
        corrections.start_seat_change(order.pk, "B1", "A1", staff(), "desk", "x")
    assert error.value.code == "settlement_not_allowed"


# ---- payment link -----------------------------------------------------------------------------


def fake() -> FakeProvider:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    return provider


def waiting_change():  # type: ignore[no-untyped-def]
    mode("link")
    order, _, item = one_order("B1")
    change = corrections.start_seat_change(order.pk, "B1", "A1", staff())
    return order, item, change


def pay(change: SeatChange, now=None):  # type: ignore[no-untyped-def]
    if not change.payments.exists():
        payments.start_change_checkout(change.pk, "https://shop/return")
    payment = change.payments.get()
    headers, body = fake().make_webhook(
        payment.session_id, payment.amount_minor, payment.currency_code
    )
    return payment, payments.handle_event(fake().verify_webhook(headers, body), "fake", now)


def test_the_buyer_keeps_the_old_seat_until_the_link_is_paid() -> None:
    order, item, change = waiting_change()
    item.refresh_from_db()
    assert change.status == SeatChange.WAITING
    assert item.seat_key == "B1"
    assert item.tickets.get().status == Ticket.VALID
    assert seat_row(order, "B1").status == OccurrenceSeat.SOLD
    assert seat_row(order, "A1").status == OccurrenceSeat.HELD
    with pytest.raises(services.BookingError) as error:
        services.create_hold(guest(9), order.occurrence_id, ["A1"])
    assert error.value.seat_keys == ["A1"]
    with pytest.raises(services.BookingError) as again:
        corrections.start_seat_change(order.pk, "B1", "A2", staff(), "waive")
    assert again.value.code == "change_in_progress"


def test_paying_the_link_completes_the_swap_and_raises_the_total() -> None:
    order, item, change = waiting_change()
    payment, result = pay(change)
    order.refresh_from_db()
    item.refresh_from_db()
    assert result == corrections.COMPLETED
    assert item.seat_key == "A1"
    assert order.total_minor == 5000
    assert seat_row(order, "B1").status == OccurrenceSeat.AVAILABLE
    assert seat_row(order, "A1").status == OccurrenceSeat.SOLD
    assert payment.amount_minor == 2000
    assert any("tickets" in m.subject.lower() for m in mail.outbox)


def test_repeating_the_payment_notice_swaps_once() -> None:
    _, _, change = waiting_change()
    payments.start_change_checkout(change.pk, "x")
    payment = change.payments.get()
    for _ in range(2):
        headers, body = fake().make_webhook(
            payment.session_id, payment.amount_minor, payment.currency_code, event_id="evt1"
        )
        payments.handle_event(fake().verify_webhook(headers, body), "fake")
    assert AuditEntry.objects.filter(action="order.seat_changed").count() == 1


def test_a_second_payment_for_a_finished_change_is_harmless() -> None:
    _, _, change = waiting_change()
    pay(change)
    assert corrections.complete_paid_change(change.pk) == corrections.ALREADY_DONE


def test_an_unpaid_link_expires_and_the_buyer_keeps_the_old_seat() -> None:
    order, item, change = waiting_change()
    later = change.hold_expires_at + timedelta(seconds=1)
    assert corrections.expire_seat_changes(change.hold_expires_at - timedelta(seconds=1)) == 0
    assert corrections.expire_seat_changes(later) == 1
    change.refresh_from_db()
    item.refresh_from_db()
    assert change.status == SeatChange.EXPIRED
    assert item.seat_key == "B1"
    assert seat_row(order, "A1").status == OccurrenceSeat.AVAILABLE
    assert tasks.expire()["seat_changes"] == 0


def test_a_new_change_starts_once_the_old_link_lapsed() -> None:
    order, _item, change = waiting_change()
    later = change.hold_expires_at + timedelta(seconds=1)
    again = corrections.start_seat_change(order.pk, "B1", "A2", staff(), "waive", now=later)
    assert again.status == SeatChange.DONE
    change.refresh_from_db()
    assert change.status == SeatChange.EXPIRED


def test_a_late_payment_completes_if_the_seat_is_still_free() -> None:
    _order, item, change = waiting_change()
    payments.start_change_checkout(change.pk, "x")  # the buyer opened the link in time
    corrections.expire_seat_changes(change.hold_expires_at + timedelta(seconds=1))
    _, result = pay(change)
    item.refresh_from_db()
    assert result == corrections.COMPLETED
    assert item.seat_key == "A1"


def test_a_late_payment_is_refunded_if_the_seat_was_taken() -> None:
    order, item, change = waiting_change()
    later = change.hold_expires_at + timedelta(seconds=1)
    payments.start_change_checkout(change.pk, "x")
    corrections.expire_seat_changes(later)
    services.create_hold(guest(9), order.occurrence_id, ["A1"], now=later)
    payment, result = pay(change)
    payment.refresh_from_db()
    item.refresh_from_db()
    assert result == corrections.SEAT_GONE
    assert payment.status == Payment.REFUNDED
    assert item.seat_key == "B1"
    assert item.tickets.get().status == Ticket.VALID


def test_a_provider_outage_for_the_link_frees_the_seat() -> None:
    from venue_ticketing.booking import staff

    order, _item, change = waiting_change()
    fake().fail_checkout = True
    try:
        result = staff._send_link(order, change)
    finally:
        fake().fail_checkout = False
    assert result == {"status": "payment_unavailable"}
    assert seat_row(order, "A1").status == OccurrenceSeat.AVAILABLE
    change.refresh_from_db()
    assert change.status == SeatChange.EXPIRED


def test_a_change_that_is_not_waiting_cannot_start_payment() -> None:
    order, _, _ = one_order("A1")
    change = corrections.start_seat_change(order.pk, "A1", "A3", staff())
    with pytest.raises(services.BookingError):
        payments.start_change_checkout(change.pk, "x")


def test_the_payment_link_is_emailed_to_the_buyer() -> None:
    from venue_ticketing.booking import staff

    order, _, change = waiting_change()
    mail.outbox.clear()
    result = staff._send_link(order, change)
    assert result["status"] == "sent"
    assert result["url"] in mail.outbox[0].body
    assert mail.outbox[0].to == ["buyer@example.com"]


def test_a_swap_fails_cleanly_if_the_ticket_was_used_meanwhile() -> None:
    _order, item, change = waiting_change()
    Ticket.objects.update(status=Ticket.USED)
    assert corrections.complete_paid_change(change.pk) == corrections.SEAT_GONE
    item.refresh_from_db()
    assert item.seat_key == "B1"


def test_a_second_payment_for_one_seat_change_is_returned() -> None:
    order, _, change = waiting_change()
    payments.start_change_checkout(change.pk, "x")
    payments.start_change_checkout(change.pk, "x")
    results = []
    for payment in change.payments.order_by("created_at"):
        headers, body = fake().make_webhook(
            payment.session_id, payment.amount_minor, payment.currency_code
        )
        results.append(payments.handle_event(fake().verify_webhook(headers, body), "fake"))
    assert results == [corrections.COMPLETED, "extra_payment"]
    refund = order.refunds.get()
    assert refund.payment.seat_change_id == change.pk
    assert (refund.amount_minor, refund.status) == (2000, refund.SUCCEEDED)
