"""The order link that emails carry: what it opens, when it stops working, what it offers."""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail

from tests.booking.helpers import (
    api,
    on_sale_occurrence,
    paid_online,
    paid_order,
    policy_on,
)
from tests.booking.test_corrections import staff
from venue_ticketing.booking import corrections, emails, showings
from venue_ticketing.booking.models import Order
from venue_ticketing.catalog.models import Postponement
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Refund

pytestmark = pytest.mark.django_db


def _status(order: Order, token: str) -> int:
    return api().get(f"/api/v1/orders/{order.pk}?token={token}").status_code


def _sent_body(order: Order) -> str:
    mail.outbox.clear()
    emails.send_confirmation(order)
    return str(mail.outbox[0].body)


def test_the_emailed_link_opens_the_order_and_is_the_same_every_time() -> None:
    order, checkout_token = paid_order()
    link = emails.order_link(order)
    assert link in _sent_body(order)
    assert link in _sent_body(order)
    assert _status(order, link.split("token=")[1]) == 200
    assert _status(order, checkout_token) == 200  # the browser's own link still works
    assert _status(order, "0" * 64) == 404


def test_cancelling_is_offered_only_when_the_order_can_be_cancelled() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1"], occurrence=occurrence)
    assert "To view your tickets, please use this link:" in _sent_body(order)
    policy_on()
    cancellable, _ = paid_order(["A2"], who=2, occurrence=occurrence)
    body = _sent_body(cancellable)
    assert "To view your tickets or cancel your order, please use this link:" in body
    assert "refund" not in body


def test_correcting_the_email_ends_the_old_emailed_link() -> None:
    order, _ = paid_order()
    old = emails.order_link(order).split("token=")[1]
    corrections.correct_email(order.pk, "new@example.com", staff())
    order.refresh_from_db()
    assert _status(order, old) == 404
    assert _status(order, emails.order_link(order).split("token=")[1]) == 200


def test_a_postponement_without_a_date_keeps_the_link(monkeypatch: Any) -> None:
    order, token = paid_order()
    later = order.occurrence.ends_at + timedelta(days=31)
    showings.announce_postponement(order.occurrence.pk, staff(), Postponement.KEEP)
    monkeypatch.setattr("venue_ticketing.booking.access.timezone.now", lambda: later)
    assert _status(order, token) == 200


@pytest.mark.parametrize("kind", ["cancelled", "showing_cancelled", "refunded"])
def test_other_order_emails_carry_the_link(kind: str) -> None:
    order, _ = paid_order()
    mail.outbox.clear()
    if kind == "cancelled":
        emails.notify_cancelled(order)
    elif kind == "showing_cancelled":
        emails.notify_showing_cancelled(order)
    else:
        emails.notify_refunded(order, 100)
    assert emails.order_link(order) in mail.outbox[0].body


def test_the_order_page_is_told_what_was_refunded_and_what_is_waiting() -> None:
    order, _ = paid_online(["A1"])
    token = emails.order_link(order).split("token=")[1]

    def refunded() -> dict[str, str | None]:
        return dict(api().get(f"/api/v1/orders/{order.pk}?token={token}").json()["refunded"])

    money = TenantSettings.load().format_amount
    assert refunded() == {"returned_display": None, "pending_display": None}
    sent, _waiting = (
        refunds.create_refunds(order.pk, amount, Refund.STAFF)[0] for amount in (1000, 500)
    )
    assert refunded() == {"returned_display": None, "pending_display": money(1500)}
    refunds.process_refund(sent.pk)
    assert refunded() == {"returned_display": money(1000), "pending_display": money(500)}
