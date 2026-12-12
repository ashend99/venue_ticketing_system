"""Staff and buyer endpoints for cancelling, refunding and postponing."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core import mail
from kombu.exceptions import OperationalError
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import (
    on_sale_occurrence,
    paid_online,
    paid_online_token,
    pending_order,
    policy_on,
)
from tests.booking.test_showings import second_showing
from venue_ticketing.access.services import set_permissions
from venue_ticketing.approvals import services as approvals
from venue_ticketing.approvals.models import ApprovalRequest, ApprovalStatus
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import tasks
from venue_ticketing.booking.models import Order, OrderCode, PostponementNotice
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.payments.models import Refund
from venue_ticketing.payments.providers import FakeProvider, get_provider

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin"


def fake() -> FakeProvider:
    provider = get_provider()
    assert isinstance(provider, FakeProvider)
    return provider


@pytest.fixture(autouse=True)
def reset_fake() -> None:
    fake().fail_refund = False
    fake().refunds_made = {}
    fake().refund_calls_paid = 0


def client_for(role: str) -> tuple[APIClient, Any]:
    user = make_user(role)
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def approved(action: str, requester: Any) -> ApprovalRequest:
    request = approvals.request_approval(requester, action, "needed")
    return approvals.approve(request, make_user("owner"))


def post(client: APIClient, url: str, body: dict[str, Any] | None = None, **extra: Any) -> Any:
    return client.post(url, body or {}, format="json", **extra)


# ---- cancel an order -----------------------------------------------------------------------------


def test_cancelling_needs_an_approval_for_box_office() -> None:
    order, _ = paid_online(["A1", "A2"])
    client, user = client_for("box_office")
    url = f"{ADMIN}/orders/{order.pk}/cancel"
    refused = post(client, url)
    assert refused.status_code == 403
    assert refused.json()["detail"].startswith("This action needs")
    assert Order.objects.get(pk=order.pk).status == Order.PAID
    approval = approved("order.cancel", user)
    mail.outbox.clear()
    done = post(client, url, {"seat_keys": ["A1"], "approval_id": str(approval.pk), "reason": "x"})
    assert done.status_code == 200
    body = done.json()
    assert {i["seat_key"]: i["cancelled"] for i in body["items"]} == {"A1": True, "A2": False}
    assert body["refunds"] == []
    assert len(mail.outbox) == 1
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.USED


def test_a_failed_cancel_keeps_its_approval() -> None:
    order, _ = paid_online(["A1"])
    client, user = client_for("box_office")
    url = f"{ADMIN}/orders/{order.pk}/cancel"
    first = approved("order.cancel", user)
    assert post(client, url, {"approval_id": str(first.pk)}).status_code == 200
    second = approved("order.cancel", user)
    again = post(client, url, {"approval_id": str(second.pk)})
    assert again.status_code == 409
    assert again.json()["code"] == "already_cancelled"
    second.refresh_from_db()
    assert second.status == ApprovalStatus.APPROVED  # not spent by a failed action


def test_cancel_and_refund_needs_both_permissions() -> None:
    order, _ = paid_online(["A1", "A2"])
    client, user = client_for("manager")  # may cancel, but a refund needs approval
    url = f"{ADMIN}/orders/{order.pk}/cancel"
    refused = post(client, url, {"refund": True})
    assert refused.status_code == 403
    assert Order.objects.get(pk=order.pk).status == Order.PAID  # nothing happened at all
    approval = approved("refund.create", user)
    done = post(client, url, {"refund": True, "refund_approval_id": str(approval.pk)})
    assert done.status_code == 200
    body = done.json()
    assert body["status"] == "cancelled"
    assert [r["amount_minor"] for r in body["refunds"]] == [10000]  # filled in by default
    assert body["refunds"][0]["status"] == "succeeded"
    assert body["refunds"][0]["route"] == "staff"
    assert body["refundable_minor"] == 0
    refund = Refund.objects.get()
    assert refund.approval_id == approval.pk
    assert refund.requested_by == user


def test_the_refund_amount_can_be_edited() -> None:
    order, _ = paid_online(["A1", "A2"])
    client, _ = client_for("owner")
    done = post(client, f"{ADMIN}/orders/{order.pk}/cancel", {"refund": True, "refund_minor": 1234})
    assert [r["amount_minor"] for r in done.json()["refunds"]] == [1234]


def test_a_failed_refund_does_not_undo_the_cancellation() -> None:
    order, _ = paid_online(["A1"])
    client, _ = client_for("owner")
    fake().fail_refund = True
    done = post(client, f"{ADMIN}/orders/{order.pk}/cancel", {"refund": True})
    assert done.status_code == 200
    assert done.json()["status"] == "cancelled"
    assert done.json()["refunds"][0]["status"] == "failed"


def test_a_role_that_may_never_refund_cannot_cancel_and_refund() -> None:
    order, _ = paid_online(["A1"])
    client, user = client_for("manager")
    set_permissions(user.role, {"refund.create": "not_allowed"})
    refused = post(client, f"{ADMIN}/orders/{order.pk}/cancel", {"refund": True})
    assert refused.status_code == 403
    assert "not allowed" in refused.json()["detail"]
    assert Order.objects.get(pk=order.pk).status == Order.PAID
    assert (
        post(client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 5}).status_code == 403
    )


def test_signed_out_users_cannot_cancel_or_refund() -> None:
    order, _ = paid_online()
    anonymous = APIClient()
    assert post(anonymous, f"{ADMIN}/orders/{order.pk}/cancel").status_code == 403
    assert (
        post(anonymous, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 1}).status_code
        == 403
    )
    assert anonymous.get(f"{ADMIN}/refunds").status_code == 403


# ---- refunds -------------------------------------------------------------------------------------


def test_a_refund_on_its_own_and_a_double_click() -> None:
    order, _ = paid_online(["A1", "A2"])
    client, user = client_for("box_office")
    url = f"{ADMIN}/orders/{order.pk}/refunds"
    assert post(client, url, {"amount_minor": 500}).status_code == 403  # needs approval
    approval = approved("refund.create", user)
    body = {"amount_minor": 500, "seat_keys": ["A1"], "approval_id": str(approval.pk)}
    first = post(client, url, body, HTTP_IDEMPOTENCY_KEY="click-1")
    again = post(client, url, body, HTTP_IDEMPOTENCY_KEY="click-1")
    assert first.status_code == again.status_code == 201
    assert Refund.objects.count() == 1  # the second click got the first answer
    assert {i["seat_key"]: i["refunded_minor"] for i in first.json()["items"]}["A1"] == 500
    assert first.json()["status"] == "paid"  # a refund alone cancels nothing


def test_a_refund_above_what_was_paid_is_refused_with_a_reason() -> None:
    order, _ = paid_online(["A1"])
    client, _ = client_for("owner")
    answer = post(client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 5001})
    assert answer.status_code == 409
    assert answer.json()["code"] == "refund_exceeds_paid"
    assert (
        post(client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 0}).status_code == 400
    )


def test_the_refund_queue_retry_and_mark_done() -> None:
    order, _ = paid_online(["A1", "A2"])
    owner_client, _ = client_for("owner")
    fake().fail_refund = True
    first = post(owner_client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 5000})
    assert first.json()["refunds"][0]["status"] == "failed"
    post(owner_client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 5000})
    queue = owner_client.get(f"{ADMIN}/refunds").json()
    assert len(queue) == 2
    assert queue[0]["reference"] == order.reference
    stuck, other = queue[0]["id"], queue[1]["id"]
    fake().fail_refund = False
    retried = post(owner_client, f"{ADMIN}/refunds/{stuck}/retry")
    assert retried.json()["outcome"] == "succeeded"
    assert post(owner_client, f"{ADMIN}/refunds/{stuck}/retry").status_code == 409
    assert post(owner_client, f"{ADMIN}/refunds/{other}/mark-done", {}).status_code == 400
    done = post(owner_client, f"{ADMIN}/refunds/{other}/mark-done", {"reference": "cash 7"})
    assert done.json()["status"] == "manual"
    assert owner_client.get(f"{ADMIN}/refunds").json() == []
    # Box office needs an approval to mark one done by hand.
    box, _user = client_for("box_office")
    third = post(owner_client, f"{ADMIN}/orders/{order.pk}/refunds", {"amount_minor": 0 + 1})
    assert third.status_code == 409  # all of it is already refunded
    assert post(box, f"{ADMIN}/refunds/{other}/mark-done", {"reference": "x"}).status_code == 403


# ---- showings ------------------------------------------------------------------------------------


def test_cancelling_a_showing_by_role() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    url = f"{ADMIN}/occurrences/{occurrence.pk}/cancel"
    box, _ = client_for("box_office")
    assert post(box, url).status_code == 403  # not allowed at all
    manager, user = client_for("manager")
    assert post(manager, url).status_code == 403  # needs approval
    approval = approved("occurrence.cancel", user)
    mail.outbox.clear()
    done = post(manager, url, {"reason": "storm", "approval_id": str(approval.pk)})
    assert done.status_code == 200
    # The queued job ran at once in tests: every order is cancelled.
    assert done.json() == {
        "occurrence_id": str(occurrence.pk),
        "status": "cancelled",
        "total": 1,
        "remaining": 0,
    }
    assert Order.objects.get().status == Order.CANCELLED
    assert Refund.objects.count() == 0
    assert len(mail.outbox) == 1


def test_refunding_a_cancelled_showing_is_its_own_action() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    paid_online(["A2"], 2, occurrence)
    owner_client, _ = client_for("owner")
    post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/cancel")
    box, user = client_for("box_office")
    url = f"{ADMIN}/occurrences/{occurrence.pk}/refunds"
    assert post(box, url).status_code == 403
    approval = approved("refund.create", user)
    done = post(box, url, {"approval_id": str(approval.pk)})
    assert done.json() == {"refunds": 2}
    assert post(owner_client, url).json() == {"refunds": 0}  # safe to press again
    progress = owner_client.get(f"{ADMIN}/occurrences/{occurrence.pk}/progress").json()
    assert (progress["status"], progress["remaining"]) == ("cancelled", 0)
    assert owner_client.get(f"{ADMIN}/occurrences/{uuid_zero()}/progress").status_code == 404


def uuid_zero() -> str:
    return "00000000-0000-0000-0000-000000000000"


def test_cancelling_an_event_cancels_its_showings() -> None:
    first = on_sale_occurrence()
    paid_online(["A1"], 1, first)
    second = second_showing(first)
    owner_client, _ = client_for("owner")
    done = post(owner_client, f"{ADMIN}/events/{first.event_id}/cancel", {"reason": "closing"})
    assert done.status_code == 200
    assert len(done.json()["occurrences"]) == 2
    assert set(Occurrence.objects.values_list("status", flat=True)) == {Occurrence.CANCELLED}
    assert second.pk
    missing = post(owner_client, f"{ADMIN}/events/{uuid_zero()}/cancel")
    assert missing.status_code == 404


def test_a_down_queue_does_not_fail_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("no broker")

    monkeypatch.setattr(tasks.run_cancellation, "delay", broken)
    owner_client, _ = client_for("owner")
    done = post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/cancel")
    assert done.status_code == 200
    assert done.json()["remaining"] == 1  # left for the sweep that runs every few minutes
    assert tasks.resume_showing_jobs()["cancelled"] == 1
    assert Order.objects.get().status == Order.CANCELLED


def test_postponing_by_role_and_what_the_screen_reads_back() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    url = f"{ADMIN}/occurrences/{occurrence.pk}/postpone"
    box, _ = client_for("box_office")
    assert post(box, url, {"option": "keep"}).status_code == 403
    manager, user = client_for("manager")
    assert post(manager, url, {"option": "keep"}).status_code == 403  # needs approval
    approval = approved("occurrence.postpone", user)
    mail.outbox.clear()
    done = post(
        manager, url, {"option": "keep", "message": "Sorry", "approval_id": str(approval.pk)}
    )
    assert done.status_code == 201
    assert done.json()["status"] == "postponed"
    assert done.json()["plan"]["new_starts_at"] is None
    assert len(mail.outbox) == 1  # the one buyer was emailed
    detail = manager.get(f"{ADMIN}/occurrences/{occurrence.pk}/postponement").json()
    assert (detail["emails_sent"], detail["emails_waiting"]) == (1, 0)
    assert detail["call_list"] == []
    assert manager.get(f"{ADMIN}/occurrences/{occurrence.pk}/call-list").json() == []
    assert manager.get(f"{ADMIN}/occurrences/{uuid_zero()}/postponement").status_code == 404


def test_the_postponement_detail_for_a_showing_never_postponed() -> None:
    occurrence = on_sale_occurrence()
    client, _ = client_for("manager")
    assert client.get(f"{ADMIN}/occurrences/{occurrence.pk}/postponement").json() == {
        "plan": None,
        "call_list": [],
    }


def test_setting_the_new_date_through_the_api() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    owner_client, _ = client_for("owner")
    post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/postpone", {"option": "keep"})
    start = datetime.now(UTC) + timedelta(days=60)
    body = {
        "new_starts_at": start.isoformat(),
        "new_ends_at": (start + timedelta(hours=2)).isoformat(),
    }
    mail.outbox.clear()
    done = post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/new-date", body)
    assert done.status_code == 200
    assert done.json()["status"] == "published"
    assert PostponementNotice.objects.filter(kind="date_set", sent_at__isnull=False).count() == 1
    assert len(mail.outbox) == 1
    again = post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/new-date", body)
    assert again.status_code == 409


def test_a_bad_postponement_plan_is_a_clear_error() -> None:
    occurrence = on_sale_occurrence()
    owner_client, _ = client_for("owner")
    url = f"{ADMIN}/occurrences/{occurrence.pk}/postpone"
    assert post(owner_client, url, {"option": "bogus"}).status_code == 400
    refused = post(owner_client, url, {"option": "keep_refund"})
    assert refused.status_code == 400
    assert refused.json()["code"] == "refund_window_required"


def test_start_over_through_the_api_refunds_everyone() -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)
    paid_online(["B1"], 2, occurrence)
    owner_client, _ = client_for("owner")
    start = datetime.now(UTC) + timedelta(days=60)
    done = post(
        owner_client,
        f"{ADMIN}/occurrences/{occurrence.pk}/postpone",
        {
            "option": "start_over",
            "new_starts_at": start.isoformat(),
            "new_ends_at": (start + timedelta(hours=2)).isoformat(),
        },
    )
    assert done.status_code == 201
    assert (done.json()["total"], done.json()["remaining"]) == (2, 0)
    assert Refund.objects.filter(status=Refund.SUCCEEDED).count() == 2
    assert AuditEntry.objects.filter(action="occurrence.postponed").count() == 1


def test_a_failed_email_shows_on_the_call_list(monkeypatch: pytest.MonkeyPatch) -> None:
    occurrence = on_sale_occurrence()
    paid_online(["A1"], 1, occurrence)

    def refuse(notice: Any) -> None:
        raise OSError("bounced")

    monkeypatch.setattr("venue_ticketing.booking.emails.notify_postponed", refuse)
    owner_client, _ = client_for("owner")
    post(owner_client, f"{ADMIN}/occurrences/{occurrence.pk}/postpone", {"option": "keep"})
    rows = owner_client.get(f"{ADMIN}/occurrences/{occurrence.pk}/call-list").json()
    assert [r["email"] for r in rows] == ["buyer@example.com"]
    detail = owner_client.get(f"{ADMIN}/occurrences/{occurrence.pk}/postponement").json()
    assert len(detail["call_list"]) == 1


# ---- the buyer's side ----------------------------------------------------------------------------


def test_the_buyer_sees_what_cancelling_would_do() -> None:
    policy_on()
    order, _, token = paid_online_token(["A1"])
    client = APIClient()
    body = client.get(f"/api/v1/orders/{order.pk}?token={token}").json()
    assert body["cancellation"]["available"] is True
    assert body["cancellation"]["percent"] == 100
    assert (
        body["cancellation"]["refund_display"] == "Rs. 5,000.00"
        or body["cancellation"]["refund_minor"] == 5000
    )
    assert body["postponement"] is None
    assert body["items"][0]["cancelled"] is False


def test_the_buyer_cancels_on_the_site_with_a_code() -> None:
    policy_on()
    order, _, token = paid_online_token(["A1", "A2"])
    client = APIClient()
    headers: dict[str, Any] = {"HTTP_X_ORDER_TOKEN": token}
    mail.outbox.clear()
    assert client.post(f"/api/v1/orders/{order.pk}/cancel-code", **headers).json() == {
        "status": "sent"
    }
    code = OrderCode.objects.get().code_hash  # only the hash is stored
    assert code
    sent = mail.outbox[0].body
    digits = sent.split("code to cancel your order: ")[1][:6]
    wrong = client.post(
        f"/api/v1/orders/{order.pk}/cancel", {"code": "abc"}, format="json", **headers
    )
    assert wrong.json()["code"] == "code_invalid"
    done = client.post(
        f"/api/v1/orders/{order.pk}/cancel", {"code": digits}, format="json", **headers
    )
    assert done.status_code == 200
    assert done.json() == {"status": "cancelled", "refund_minor": 10000}
    assert Order.objects.get().status == Order.CANCELLED
    assert Refund.objects.get().route == Refund.SITE_POLICY
    assert client.post(f"/api/v1/orders/{order.pk}/cancel-code", **headers).status_code == 409


def test_a_stranger_cannot_cancel() -> None:
    policy_on()
    order, _, _ = paid_online_token(["A1"])
    stranger = APIClient()
    assert stranger.post(f"/api/v1/orders/{order.pk}/cancel-code").status_code == 404
    assert (
        stranger.post(
            f"/api/v1/orders/{order.pk}/cancel", {"code": "123456"}, format="json"
        ).status_code
        == 404
    )


def test_the_buyer_takes_a_postponement_refund_through_the_api() -> None:
    order, _, token = paid_online_token(["A1"])
    owner_client, _ = client_for("owner")
    until = datetime.now(UTC) + timedelta(days=4)
    post(
        owner_client,
        f"{ADMIN}/occurrences/{order.occurrence_id}/postpone",
        {"option": "keep_refund", "refund_until": until.isoformat(), "refund_percent": 90},
    )
    client = APIClient()
    headers: dict[str, Any] = {"HTTP_X_ORDER_TOKEN": token}
    seen = client.get(f"/api/v1/orders/{order.pk}?token={token}").json()
    assert seen["postponement"]["option"] == "keep_refund"
    assert seen["postponement"]["refund_offer"]["percent"] == 90
    mail.outbox.clear()
    client.post(f"/api/v1/orders/{order.pk}/postponement-refund-code", **headers)
    digits = mail.outbox[0].body.split("code to take your refund: ")[1][:6]
    done = client.post(
        f"/api/v1/orders/{order.pk}/postponement-refund", {"code": digits}, format="json", **headers
    )
    assert done.json() == {"status": "refunded", "refund_minor": 4500}
    assert Refund.objects.get().route == Refund.POSTPONEMENT_OFFER
    again = client.post(f"/api/v1/orders/{order.pk}/postponement-refund-code", **headers)
    assert again.status_code == 409
    assert again.json()["code"] == "refund_not_available"


def test_a_pending_order_shows_no_cancellation() -> None:
    order, token = pending_order(["A1"])
    body = APIClient().get(f"/api/v1/orders/{order.pk}?token={token}").json()
    assert body["cancellation"]["available"] is False
    assert body["cancellation"]["reason"] == "not_offered"
