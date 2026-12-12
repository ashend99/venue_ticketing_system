"""Staff order endpoints: permissions, approvals, and the audit trail."""

from typing import Any

import pytest
from django.core import mail
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import paid_order, pending_order
from venue_ticketing.approvals import services as approvals
from venue_ticketing.approvals.models import ApprovalRequest, ApprovalStatus
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking.models import Order, SeatChange
from venue_ticketing.core.models import TenantSettings

pytestmark = pytest.mark.django_db


def client_for(role: str) -> tuple[APIClient, Any]:
    user = make_user(role)
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def approved(action: str, requester: Any) -> ApprovalRequest:
    """An approval granted by a manager for the requester's action."""
    request = approvals.request_approval(requester, action, "needed")
    return approvals.approve(request, make_user("manager"))


def test_signed_out_users_see_nothing() -> None:
    order, _ = paid_order()
    assert APIClient().get("/api/v1/admin/orders").status_code == 403
    assert APIClient().get(f"/api/v1/admin/orders/{order.pk}").status_code == 403


def test_staff_can_find_and_open_orders() -> None:
    order, _ = paid_order()
    client, _ = client_for("box_office")
    by_email = client.get("/api/v1/admin/orders?q=BUYER@exam").json()
    by_reference = client.get(f"/api/v1/admin/orders?q={order.reference[:4].lower()}")
    assert by_email[0]["reference"] == order.reference
    assert by_reference.json()[0]["id"] == str(order.pk)
    assert client.get("/api/v1/admin/orders?q=nobody").json() == []
    assert len(client.get("/api/v1/admin/orders").json()) == 1
    detail = client.get(f"/api/v1/admin/orders/{order.pk}").json()
    assert len(detail["tickets"]) == 2
    assert detail["seat_changes"] == []
    missing = client.get("/api/v1/admin/orders/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


def test_a_role_without_order_view_is_refused() -> None:
    from venue_ticketing.access.services import set_permissions

    client, user = client_for("box_office")
    set_permissions(user.role, {"order.view": "not_allowed"})
    assert client.get("/api/v1/admin/orders").status_code == 403
    missing = "/api/v1/admin/orders/00000000-0000-0000-0000-000000000000"
    assert client.get(missing).status_code == 403


def test_resend_is_allowed_for_box_office_and_audited() -> None:
    order, _ = paid_order()
    client, _ = client_for("box_office")
    mail.outbox.clear()
    assert client.post(f"/api/v1/admin/orders/{order.pk}/resend").json() == {"status": "sent"}
    assert len(mail.outbox) == 1
    assert AuditEntry.objects.filter(action="order.resent").count() == 1


def test_resend_refuses_an_unpaid_order() -> None:
    order, _ = pending_order()
    client, _ = client_for("manager")
    assert client.post(f"/api/v1/admin/orders/{order.pk}/resend").status_code == 409


def test_correcting_an_email_needs_approval_for_box_office() -> None:
    order, _ = paid_order()
    client, user = client_for("box_office")
    url = f"/api/v1/admin/orders/{order.pk}/contact"
    refused = client.patch(url, {"email": "new@example.com"}, format="json")
    assert refused.status_code == 403
    assert refused.json()["detail"].startswith("This action needs")
    approval = approved("order.correct_email", user)
    done = client.patch(
        url, {"email": "new@example.com", "approval_id": str(approval.pk)}, format="json"
    )
    assert done.status_code == 200
    assert done.json()["email"] == "new@example.com"
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.USED
    # The same approval cannot be used again.
    again = client.patch(
        url, {"email": "other@example.com", "approval_id": str(approval.pk)}, format="json"
    )
    assert again.status_code == 403
    assert AuditEntry.objects.filter(action="order.email_corrected").count() == 1


def test_an_approval_for_another_action_or_that_does_not_exist_is_refused() -> None:
    order, _ = paid_order()
    client, user = client_for("box_office")
    url = f"/api/v1/admin/orders/{order.pk}/contact"
    wrong = approved("order.change_seat", user)
    body = {"email": "new@example.com"}
    assert (
        client.patch(url, {**body, "approval_id": str(wrong.pk)}, format="json").status_code == 403
    )
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.patch(url, {**body, "approval_id": missing}, format="json").status_code == 403


def test_a_failed_action_does_not_use_up_the_approval() -> None:
    order, _ = paid_order()
    client, user = client_for("box_office")
    approval = approved("order.correct_email", user)
    url = f"/api/v1/admin/orders/{order.pk}/contact"
    same = client.patch(
        url, {"email": "buyer@example.com", "approval_id": str(approval.pk)}, format="json"
    )
    assert same.status_code == 400
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.APPROVED


def test_a_manager_corrects_an_email_directly_and_both_addresses_hear_of_it() -> None:
    order, _ = paid_order()
    client, _ = client_for("manager")
    mail.outbox.clear()
    response = client.patch(
        f"/api/v1/admin/orders/{order.pk}/contact", {"email": "new@example.com"}, format="json"
    )
    assert response.status_code == 200
    assert {tuple(m.to) for m in mail.outbox} == {("new@example.com",), ("buyer@example.com",)}
    assert (
        client.patch(
            f"/api/v1/admin/orders/{order.pk}/contact", {"email": "not-an-email"}, format="json"
        ).status_code
        == 400
    )


def seat_change(client: APIClient, order: Order, **body: Any) -> Any:
    return client.post(f"/api/v1/admin/orders/{order.pk}/seat-changes", body, format="json")


def test_a_manager_changes_a_seat_and_the_buyer_is_emailed() -> None:
    order, _ = paid_order(["A1"])
    client, _ = client_for("manager")
    mail.outbox.clear()
    response = seat_change(client, order, old_seat="A1", new_seat="A3")
    assert response.status_code == 201
    body = response.json()
    assert body["change"]["status"] == "done"
    assert body["order"]["items"][0]["seat_key"] == "A3"
    assert len(mail.outbox) == 1
    assert body["order"]["seat_changes"][0]["new_seat_key"] == "A3"


def test_box_office_changing_a_seat_needs_approval_and_a_clash_keeps_it() -> None:
    order, _ = paid_order(["A1"])
    client, user = client_for("box_office")
    assert seat_change(client, order, old_seat="A1", new_seat="A3").status_code == 403
    approval = approved("order.change_seat", user)
    clash = seat_change(client, order, old_seat="A1", new_seat="Q9", approval_id=str(approval.pk))
    assert clash.status_code == 409
    assert clash.json()["code"] == "seat_unavailable"
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.APPROVED
    ok = seat_change(client, order, old_seat="A1", new_seat="A3", approval_id=str(approval.pk))
    assert ok.status_code == 201


def test_waiving_a_price_difference_needs_its_own_permission() -> None:
    order, _ = paid_order(["B1"])
    manager, _ = client_for("manager")
    refused = seat_change(manager, order, old_seat="B1", new_seat="A1", settle="waive")
    assert refused.status_code == 403
    owner, _ = client_for("owner")
    assert (
        seat_change(owner, order, old_seat="B1", new_seat="A1", settle="waive").status_code == 201
    )


def test_the_desk_reference_is_required_over_the_api() -> None:
    order, _ = paid_order(["B1"])
    client, _ = client_for("manager")
    missing = seat_change(client, order, old_seat="B1", new_seat="A1", settle="desk")
    assert missing.status_code == 400
    assert missing.json()["code"] == "reference_required"
    ok = seat_change(client, order, old_seat="B1", new_seat="A1", settle="desk", reference="CASH-1")
    assert ok.json()["change"]["settlement"] == "desk"


def test_a_payment_link_change_returns_the_link_and_waits() -> None:
    settings = TenantSettings.load()
    settings.price_difference_mode = "link"
    settings.save()
    order, _ = paid_order(["B1"])
    client, _ = client_for("manager")
    mail.outbox.clear()
    response = seat_change(client, order, old_seat="B1", new_seat="A1")
    assert response.status_code == 201
    body = response.json()
    assert body["change"]["status"] == "waiting_for_payment"
    assert body["payment"]["url"].startswith("http")
    assert body["order"]["items"][0]["seat_key"] == "B1"
    assert SeatChange.objects.get().payments.count() == 1


def test_every_outcome_is_audited_with_who_and_what() -> None:
    """The phase gate: staff correct an email and change a seat, and both are on record."""
    order, _ = paid_order(["A1"])
    client, user = client_for("manager")
    client.patch(
        f"/api/v1/admin/orders/{order.pk}/contact", {"email": "new@example.com"}, format="json"
    )
    seat_change(client, order, old_seat="A1", new_seat="A3")
    client.post(f"/api/v1/admin/orders/{order.pk}/resend")
    actions = list(AuditEntry.objects.order_by("created_at").values_list("action", "actor"))
    assert [a for a, _ in actions if a.startswith("order.")] == [
        "order.email_corrected",
        "order.seat_changed",
        "order.resent",
    ]
    assert all(actor == user.pk for a, actor in actions if a.startswith("order."))
