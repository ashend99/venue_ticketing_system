"""Signed QR tokens and the ticket files."""

import uuid
from typing import Any

import pytest

from tests.booking.helpers import pending_order
from venue_ticketing.booking import services
from venue_ticketing.tickets import signing
from venue_ticketing.tickets.models import Ticket
from venue_ticketing.tickets.render import order_pdf, qr_svg
from venue_ticketing.tickets.services import issue_ticket

pytestmark = pytest.mark.django_db


def test_a_token_verifies_and_carries_no_personal_details() -> None:
    ticket_id = uuid.uuid4()
    token, scheme, key_id = signing.sign_ticket(ticket_id)
    verified = signing.verify_token(token)
    assert verified is not None
    assert (verified.ticket_id, verified.scheme, verified.key_id) == (ticket_id, scheme, key_id)
    assert "@" not in token


def test_the_signature_rejects_tampering() -> None:
    token, _, _ = signing.sign_ticket(uuid.uuid4())
    parts = token.split(".")
    other = signing.sign_ticket(uuid.uuid4())[0].split(".")
    forged = [
        token[:-1] + ("A" if token[-1] != "A" else "B"),
        ".".join([*parts[:3], other[3], parts[4]]),
        ".".join([*parts[:2], "k9", *parts[3:]]),
        ".".join([parts[0], "ed", *parts[2:]]),
        ".".join([*parts[:3], "nothex", parts[4]]),
        "garbage",
        "",
    ]
    for value in forged:
        assert signing.verify_token(value) is None


def test_a_valid_signature_over_a_malformed_identity_is_rejected(settings: Any) -> None:
    body = "T1.hmac.k1.nothex"
    signature = signing._sign(settings.TICKET_SIGNING_KEYS["k1"], body)
    assert signing.verify_token(f"{body}.{signature}") is None


def test_tickets_are_issued_once_per_seat_and_verify() -> None:
    order, _ = pending_order()
    services.finalise_paid_order(order.pk)
    order.refresh_from_db()
    tickets = list(Ticket.objects.all())
    assert len(tickets) == 2
    for ticket in tickets:
        verified = signing.verify_token(ticket.token)
        assert verified is not None
        assert verified.ticket_id == ticket.pk
    assert order.paid_at is not None
    again = issue_ticket(tickets[0].order_item, tickets[0].occurrence, order.paid_at)
    assert again == tickets[0]
    assert Ticket.objects.count() == 2
    assert str(tickets[0]).startswith(tickets[0].seat_key)


def test_old_keys_still_verify_after_rotation(settings: Any) -> None:
    settings.TICKET_SIGNING_KEYS = {"k1": "old"}
    token, _, _ = signing.sign_ticket(uuid.uuid4())
    settings.TICKET_SIGNING_KEYS = {"k2": "new", "k1": "old"}
    assert signing.current_key_id() == "k2"
    assert signing.verify_token(token) is not None
    settings.TICKET_SIGNING_KEYS = {"k2": "new"}
    assert signing.verify_token(token) is None


def test_a_forged_code_opens_no_ticket() -> None:
    from venue_ticketing.tickets.services import valid_ticket_for

    assert valid_ticket_for("garbage") is None


def test_qr_and_pdf_render() -> None:
    order, _ = pending_order()
    services.finalise_paid_order(order.pk)
    order.refresh_from_db()
    assert b"<svg" in qr_svg("T1.hmac.k1.x.y")
    assert order_pdf(order).startswith(b"%PDF")
