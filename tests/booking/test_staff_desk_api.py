"""The box-office endpoints: showings, holds, sales, reservations, early sales and printing."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core import mail
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_online
from venue_ticketing.approvals import services as approvals
from venue_ticketing.booking import desk, emails, reservations
from venue_ticketing.booking.models import Order
from venue_ticketing.catalog.models import Occurrence, Reservation
from venue_ticketing.payments import refunds
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.tickets.models import Ticket

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin"


def client_for(role: str) -> tuple[APIClient, Any]:
    user = make_user(role)
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def post(client: APIClient, url: str, body: dict[str, Any] | None = None, **extra: Any) -> Any:
    return client.post(url, body or {}, format="json", **extra)


def hold(client: APIClient, occurrence: Occurrence, keys: list[str]) -> Any:
    return post(client, f"{ADMIN}/holds", {"occurrence": str(occurrence.pk), "seat_keys": keys})


def approved(action: str, requester: Any) -> str:
    request = approvals.request_approval(requester, action, "needed")
    return str(approvals.approve(request, make_user("owner")).pk)


# ---- what the screens read --------------------------------------------------------------------


def test_the_box_office_lists_showings_and_seats() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("box_office")
    showings = client.get(f"{ADMIN}/box-office/showings").json()
    assert [s["id"] for s in showings] == [str(occurrence.pk)]
    assert showings[0]["sale_status"] == "on_sale"
    seats = client.get(f"{ADMIN}/occurrences/{occurrence.pk}/seats").json()
    assert seats["availability"] == "AAAAAA"
    assert client.get(f"{ADMIN}/occurrences/{uuid.uuid4()}/seats").status_code == 404
    rng = client.get(f"{ADMIN}/occurrences/{occurrence.pk}/seat-range?first=A1&last=A3").json()
    assert rng["seat_keys"] == ["A1", "A2", "A3"]
    one = client.get(f"{ADMIN}/occurrences/{occurrence.pk}/seat-range?first=B2").json()
    assert one["seat_keys"] == ["B2"]


def test_signed_out_people_are_kept_out() -> None:
    assert APIClient().get(f"{ADMIN}/box-office/showings").status_code in (401, 403)


# ---- selling ------------------------------------------------------------------------------------


def test_a_box_office_user_sells_with_cash_and_prints_with_no_approval() -> None:
    occurrence = on_sale_occurrence()
    client, user = client_for("box_office")
    made = hold(client, occurrence, ["A1", "A2"])
    assert made.status_code == 201
    current = client.get(f"{ADMIN}/holds/current")
    assert current.json()["id"] == made.json()["id"]
    sold = post(
        client,
        f"{ADMIN}/sales",
        {"hold": made.json()["id"], "method": "cash"},
        HTTP_IDEMPOTENCY_KEY="k1",
    )
    assert sold.status_code == 201
    body = sold.json()
    assert body["payment"] == "paid"
    assert body["order"]["status"] == "paid"
    assert body["order"]["channel"] == "desk"
    assert body["order"]["sold_by"] == user.email
    order_id = body["order"]["id"]
    # A retry with the same key answers the same, without a second order.
    again = post(
        client,
        f"{ADMIN}/sales",
        {"hold": made.json()["id"], "method": "cash"},
        HTTP_IDEMPOTENCY_KEY="k1",
    )
    assert again.json() == body
    assert Order.objects.count() == 1 and Payment.objects.count() == 1
    printed = post(client, f"{ADMIN}/orders/{order_id}/print")
    assert printed.status_code == 200
    ticket = printed.json()["tickets"][0]
    qr = client.get(f"{ADMIN}/orders/{order_id}/tickets/{ticket['id']}/qr.svg")
    assert qr.status_code == 200 and b"<svg" in qr.content
    reprint = post(client, f"{ADMIN}/orders/{order_id}/print", {"reissue": False}).json()
    assert reprint["reprint"] is True
    detail = client.get(f"{ADMIN}/orders/{order_id}").json()
    assert set(detail["print_counts"].values()) == {2}
    assert client.get(f"{ADMIN}/orders/{order_id}/tickets/{uuid.uuid4()}/qr.svg").status_code == 404


def test_a_staff_hold_can_be_given_back_and_read_when_missing() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("box_office")
    assert client.get(f"{ADMIN}/holds/current").status_code == 404
    made = hold(client, occurrence, ["A1"]).json()
    assert client.delete(f"{ADMIN}/holds/{made['id']}").status_code == 204
    assert client.get(f"{ADMIN}/holds/current").status_code == 404


def test_a_sale_error_comes_back_with_its_code() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("box_office")
    made = hold(client, occurrence, ["A1"]).json()
    refused = post(client, f"{ADMIN}/sales", {"hold": made["id"], "method": "card_machine"})
    assert refused.status_code == 400
    assert refused.json()["code"] == "reference_required"


def test_free_tickets_need_a_manager_approval_for_box_office() -> None:
    occurrence = on_sale_occurrence()
    client, user = client_for("box_office")
    made = hold(client, occurrence, ["A1"]).json()
    body = {"hold": made["id"], "method": "free", "name": "Pat", "reason": "Press"}
    refused = post(client, f"{ADMIN}/sales", body)
    assert refused.status_code == 403
    assert not Order.objects.exists()
    body["approval_id"] = approved("order.complimentary", user)
    done = post(client, f"{ADMIN}/sales", body)
    assert done.status_code == 201
    assert done.json()["order"]["channel"] == "free"
    assert done.json()["order"]["reason"] == "Press"


def test_a_different_price_needs_the_discount_permission() -> None:
    occurrence = on_sale_occurrence()
    client, user = client_for("box_office")
    made = hold(client, occurrence, ["A1"]).json()
    body = {"hold": made["id"], "method": "cash", "prices": {"A1": 100}, "reason": "deal"}
    assert post(client, f"{ADMIN}/sales", body).status_code == 403
    body["approval_id"] = approved("order.discount", user)
    assert post(client, f"{ADMIN}/sales", body).status_code == 201


def test_a_payment_link_sale_gives_the_link_and_emails_it() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("box_office")
    made = hold(client, occurrence, ["A1"]).json()
    mail.outbox.clear()
    sold = post(
        client,
        f"{ADMIN}/sales",
        {"hold": made["id"], "method": "link", "email": "far@example.com", "channel": "phone"},
    )
    assert sold.status_code == 201
    assert sold.json()["payment"] == "ready"
    assert sold.json()["checkout_url"]
    assert [m.to for m in mail.outbox] == [["far@example.com"]]
    assert sold.json()["order"]["channel"] == "phone"
    # With no email, the staff member shows the link and nothing is sent.
    second = hold(client, occurrence, ["A2"]).json()
    mail.outbox.clear()
    no_mail = post(client, f"{ADMIN}/sales", {"hold": second["id"], "method": "link"})
    assert no_mail.json()["checkout_url"]
    assert mail.outbox == []


def test_a_desk_order_without_email_cannot_be_emailed_but_a_link_can_be_shown() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("owner")
    made = hold(client, occurrence, ["A1"]).json()
    order_id = post(client, f"{ADMIN}/sales", {"hold": made["id"], "method": "cash"}).json()[
        "order"
    ]["id"]
    resend = post(client, f"{ADMIN}/orders/{order_id}/resend")
    assert resend.status_code == 409
    assert resend.json()["code"] == "no_email"
    listed = client.get(f"{ADMIN}/orders").json()
    assert listed[0]["email"] == ""


def test_emails_skip_orders_without_an_address() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    sale = desk.complete_sale(
        user, desk.staff_hold(user, occurrence.pk, ["A1"]).pk, method=desk.CASH
    )
    mail.outbox.clear()
    emails.send_confirmation(sale.order)
    emails.send_payment_link(sale.order, "https://pay")
    emails.notify_cancelled(sale.order)
    emails.notify_refunded(sale.order, 100)
    assert mail.outbox == []


# ---- refunds on desk payments -----------------------------------------------------------------


def test_a_desk_payment_refund_goes_to_staff_to_hand_back() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    sale = desk.complete_sale(
        user, desk.staff_hold(user, occurrence.pk, ["A1"]).pk, method=desk.CASH
    )
    payment = Payment.objects.get(order=sale.order)
    refund = Refund.objects.create(
        order=sale.order,
        payment=payment,
        amount_minor=1000,
        route=Refund.STAFF,
        status=Refund.PENDING,
        reason="x",
    )
    refunds.process_refund(refund.pk)
    refund.refresh_from_db()
    assert refund.status == Refund.NEEDS_STAFF
    assert "Hand the money back" in refund.last_error
    _ = paid_online


# ---- reservations -------------------------------------------------------------------------------


def reserve_body(occurrence: Occurrence, keys: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "occurrence": str(occurrence.pk),
        "seat_keys": keys,
        "holder_name": "Sponsor",
        "ends_at": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        **extra,
    }


def test_reservations_are_made_listed_released_and_converted() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("manager")
    made = post(client, f"{ADMIN}/reservations", reserve_body(occurrence, ["A1", "A2", "A3"]))
    assert made.status_code == 201
    reservation_id = made.json()["id"]
    assert made.json()["seat_keys"] == ["A1", "A2", "A3"]
    assert client.get(f"{ADMIN}/reservations").json()[0]["id"] == reservation_id
    filtered = client.get(f"{ADMIN}/reservations?occurrence={occurrence.pk}&status=all").json()
    assert len(filtered) == 1
    released = post(client, f"{ADMIN}/reservations/{reservation_id}/release", {"seat_keys": ["A3"]})
    assert released.json()["seat_keys"] == ["A1", "A2"]
    converted = post(
        client,
        f"{ADMIN}/reservations/{reservation_id}/convert",
        {"method": "cash", "email": "s@example.com"},
        HTTP_IDEMPOTENCY_KEY="c1",
    )
    assert converted.status_code == 201
    assert converted.json()["order"]["channel"] == "reservation"
    second = post(client, f"{ADMIN}/reservations/{reservation_id}/convert", {"method": "cash"})
    assert second.status_code == 409
    assert Order.objects.count() == 1
    assert client.get(f"{ADMIN}/reservations").json() == []


def test_a_conversion_to_free_or_a_new_price_needs_its_own_permission() -> None:
    occurrence = on_sale_occurrence()
    client, user = client_for("manager")
    rid = post(client, f"{ADMIN}/reservations", reserve_body(occurrence, ["A1", "A2"])).json()["id"]
    url = f"{ADMIN}/reservations/{rid}/convert"
    free = {"method": "free", "reason": "vip"}
    assert post(client, url, free).status_code == 403
    free["extra_approval_id"] = approved("order.complimentary", user)
    assert post(client, url, {**free, "seat_keys": ["A1"]}).status_code == 201
    priced = {"method": "cash", "prices": {"A2": 5}, "reason": "deal"}
    assert post(client, url, priced).status_code == 403
    priced["extra_approval_id"] = approved("order.discount", user)
    assert post(client, url, priced).status_code == 201


def test_reserving_is_refused_for_box_office_without_approval_and_errors_show() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("box_office")
    refused = post(client, f"{ADMIN}/reservations", reserve_body(occurrence, ["A1"]))
    assert refused.status_code == 403
    assert Reservation.objects.count() == 0
    manager, _ = client_for("manager")
    bad = post(manager, f"{ADMIN}/reservations", reserve_body(occurrence, ["Q9"]))
    assert bad.status_code == 409
    assert bad.json()["code"] == "seat_unavailable"


# ---- staff early sales ------------------------------------------------------------------------


def test_opening_staff_sales_needs_one_approval_for_box_office() -> None:
    now = datetime.now(UTC)
    occurrence = on_sale_occurrence()
    Occurrence.objects.filter(pk=occurrence.pk).update(public_sales_open_at=now + timedelta(days=1))
    url = f"{ADMIN}/occurrences/{occurrence.pk}/staff-sales"
    client, user = client_for("box_office")
    body: dict[str, Any] = {"staff_sales_open_at": (now - timedelta(hours=1)).isoformat()}
    assert post(client, url, body).status_code == 403
    body["approval_id"] = approved("occurrence.open_staff_sales", user)
    done = post(client, url, body)
    assert done.status_code == 200
    assert done.json()["sale_status"] == "on_sale"
    # Staff can sell now, though the public cannot yet.
    assert hold(client, occurrence, ["A1"]).status_code == 201
    public = APIClient()
    public.cookies["guest_id"] = str(uuid.uuid4())
    assert public.post(
        "/api/v1/holds", {"occurrence": str(occurrence.pk), "seat_keys": ["B1"]}, format="json"
    ).status_code in (400, 403, 409)


def test_staff_sales_cannot_open_after_the_public_or_on_a_missing_showing() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("owner")
    url = f"{ADMIN}/occurrences/{occurrence.pk}/staff-sales"
    late = (occurrence.public_sales_open_at + timedelta(hours=1)).isoformat()
    bad = post(client, url, {"staff_sales_open_at": late})
    assert bad.status_code == 400
    assert bad.json()["code"] == "sales_times_invalid"
    cleared = post(client, url, {"staff_sales_open_at": None})
    assert cleared.status_code == 200
    assert (
        post(
            client, f"{ADMIN}/occurrences/{uuid.uuid4()}/staff-sales", {"staff_sales_open_at": None}
        ).status_code
        == 404
    )
    Occurrence.objects.filter(pk=occurrence.pk).update(status="cancelled")
    assert post(client, url, {"staff_sales_open_at": None}).status_code == 400


def test_ticket_tokens_stay_valid_after_printing() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    sale = desk.complete_sale(
        user, desk.staff_hold(user, occurrence.pk, ["A1"]).pk, method=desk.CASH
    )
    desk.print_tickets(user, sale.order.pk)
    assert Ticket.objects.filter(order_item__order=sale.order, status=Ticket.VALID).count() == 1


def desk_order(keys: list[str]) -> Order:
    occurrence = on_sale_occurrence()
    user = make_user("box_office")
    return desk.complete_sale(
        user, desk.staff_hold(user, occurrence.pk, keys).pk, method=desk.CASH
    ).order


def test_more_emails_skip_a_desk_order_with_no_address() -> None:
    from venue_ticketing.booking.models import PostponementNotice

    order = desk_order(["A1"])
    mail.outbox.clear()
    emails.send_code(order, "cancel", "123456")
    emails.notify_showing_cancelled(order)
    emails.notify_postponed(PostponementNotice(order=order))
    emails.notify_email_corrected(order, None, "tok")
    # Only the corrected address would hear anything, and it has been given none: no old mail.
    assert all("123456" not in m.body for m in mail.outbox)
    assert len(mail.outbox) <= 1


def test_a_seat_change_link_is_shown_when_the_desk_order_has_no_email() -> None:
    from venue_ticketing.core.models import TenantSettings

    tenant = TenantSettings.load()
    tenant.price_difference_mode = "link"
    tenant.save()
    order = desk_order(["B1"])
    client, _ = client_for("owner")
    changed = post(
        client,
        f"{ADMIN}/orders/{order.pk}/seat-changes",
        {"old_seat": "B1", "new_seat": "A3", "settle": "link"},
    )
    assert changed.status_code == 201, changed.json()
    assert changed.json()["payment"]["status"] == "link_only"
    assert changed.json()["payment"]["url"]


def test_converting_an_empty_list_of_seats_is_refused() -> None:
    from venue_ticketing.booking.services import BookingError

    occurrence = on_sale_occurrence()
    manager = make_user("manager")
    reservation = reservations.reserve(
        manager, occurrence.pk, ["A1"], "Sponsor", datetime.now(UTC) + timedelta(days=1)
    )
    with pytest.raises(BookingError) as error:
        desk.convert_reservation(manager, reservation.pk, method=desk.CASH, seat_keys=[])
    assert error.value.code == "nothing_to_convert"
    assert str(reservation).startswith("Sponsor")
