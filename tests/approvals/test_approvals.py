"""Unit tests for approval requests."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from venue_ticketing.access.services import set_permissions
from venue_ticketing.approvals import services
from venue_ticketing.approvals.models import ApprovalRequest, ApprovalStatus
from venue_ticketing.approvals.services import ApprovalError
from venue_ticketing.audit.models import AuditEntry

pytestmark = pytest.mark.django_db

CANCEL = "order.cancel"  # box office: needs approval, manager: allowed


def _pending(requester=None):  # type: ignore[no-untyped-def]
    return services.request_approval(
        requester or make_user("box_office"), CANCEL, "Cancel order 12", {"order": "12"}
    )


def test_a_request_is_stored_pending_and_audited() -> None:
    approval = _pending()
    assert approval.status == ApprovalStatus.PENDING
    assert approval.payload == {"order": "12"}
    assert approval.expires_at > timezone.now() + timedelta(days=6)
    assert AuditEntry.objects.filter(action="approval.requested").count() == 1
    assert "pending" in str(approval)


def test_only_actions_that_need_approval_can_be_requested() -> None:
    with pytest.raises(ApprovalError, match="does not need approval"):
        services.request_approval(make_user("manager"), CANCEL, "x")  # already allowed
    with pytest.raises(ApprovalError, match="does not need approval"):
        services.request_approval(make_user("box_office"), "occurrence.cancel", "x")  # not allowed
    with pytest.raises(ApprovalError, match="Unknown"):
        services.request_approval(make_user("box_office"), "made.up", "x")


def test_a_manager_can_approve_and_the_approval_has_a_deadline() -> None:
    approval = _pending()
    manager = make_user("manager")

    services.approve(approval, manager, "ok")

    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.APPROVED
    assert approval.decided_by == manager
    assert approval.decision_note == "ok"
    assert approval.valid_until and approval.valid_until > timezone.now() + timedelta(hours=23)
    assert AuditEntry.objects.filter(action="approval.approved").exists()


def test_a_manager_can_reject() -> None:
    approval = _pending()
    services.reject(approval, make_user("manager"), "no")
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.REJECTED
    assert approval.valid_until is None


def test_nobody_decides_their_own_request() -> None:
    manager = make_user("manager")
    set_permissions(manager.role, {"refund.create": "needs_approval"})  # already so
    approval = services.request_approval(manager, "refund.create", "Refund 5")
    with pytest.raises(ApprovalError, match="your own"):
        services.approve(approval, manager)


def test_the_approver_must_be_allowed_the_action_themselves() -> None:
    approval = services.request_approval(make_user("box_office"), "refund.create", "Refund")
    with pytest.raises(ApprovalError, match="not allowed to approve"):
        services.approve(approval, make_user("manager"))  # manager also needs approval here
    services.approve(approval, make_user("owner"))


def test_a_request_can_only_be_decided_once() -> None:
    approval = _pending()
    services.approve(approval, make_user("manager"))
    with pytest.raises(ApprovalError, match="already approved"):
        services.reject(approval, make_user("manager"))


def test_a_late_pending_request_expires() -> None:
    approval = _pending()
    later = timezone.now() + timedelta(days=8)
    with pytest.raises(ApprovalError, match="already expired"):
        services.approve(approval, make_user("manager"), now=later)
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.EXPIRED


def test_the_requester_can_withdraw_but_nobody_else() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    with pytest.raises(ApprovalError, match="Only the person"):
        services.cancel(approval, make_user("manager"))
    services.cancel(approval, requester)
    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.CANCELLED
    with pytest.raises(ApprovalError, match="already cancelled"):
        services.cancel(approval, requester)


def test_an_approval_can_be_used_once_by_its_requester_for_its_action() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    services.approve(approval, make_user("manager"))

    services.consume(approval, requester, CANCEL)

    approval.refresh_from_db()
    assert approval.status == ApprovalStatus.USED and approval.used_at
    with pytest.raises(ApprovalError, match="used"):
        services.consume(approval, requester, CANCEL)
    assert AuditEntry.objects.filter(action="approval.used").exists()


def test_an_approval_cannot_be_used_by_someone_else_or_for_something_else() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    services.approve(approval, make_user("manager"))
    with pytest.raises(ApprovalError, match="not for that action"):
        services.consume(approval, make_user("box_office"), CANCEL)
    with pytest.raises(ApprovalError, match="not for that action"):
        services.consume(approval, requester, "refund.create")


def test_an_unapproved_request_cannot_be_used() -> None:
    requester = make_user("box_office")
    with pytest.raises(ApprovalError, match="pending"):
        services.consume(_pending(requester), requester, CANCEL)


def test_an_approval_that_was_not_used_in_time_expires() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    services.approve(approval, make_user("manager"))
    with pytest.raises(ApprovalError, match="expired"):
        services.consume(approval, requester, CANCEL, now=timezone.now() + timedelta(hours=25))


def test_expire_stale_marks_late_requests() -> None:
    old_pending = _pending()
    approved = _pending()
    services.approve(approved, make_user("manager"))
    fresh = _pending()

    changed = services.expire_stale(now=timezone.now() + timedelta(days=8))
    assert changed == 3
    assert services.expire_stale(now=timezone.now() + timedelta(days=8)) == 0
    assert ApprovalRequest.objects.get(pk=fresh.pk).status == ApprovalStatus.EXPIRED
    assert ApprovalRequest.objects.get(pk=old_pending.pk).status == ApprovalStatus.EXPIRED


# ---- API ------------------------------------------------------------------------------------

URL = "/api/v1/admin/approvals"


def _client(user):  # type: ignore[no-untyped-def]
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_signed_out_requests_are_refused() -> None:
    assert APIClient().get(URL).status_code in (401, 403)


def test_staff_can_request_and_see_their_own_requests() -> None:
    ana = make_user("box_office")
    client = _client(ana)

    created = client.post(
        URL,
        {"action": CANCEL, "summary": "Cancel order 12", "payload": {"order": "12"}},
        format="json",
    )

    assert created.status_code == 201
    assert created.json()["action_label"] == "Cancel tickets"
    mine = client.get(URL).json()
    assert [r["summary"] for r in mine] == ["Cancel order 12"]
    assert client.get(URL, {"status": "approved"}).json() == []
    assert _client(make_user("box_office")).get(URL).json() == []  # others do not see it


def test_requesting_something_that_needs_no_approval_is_refused() -> None:
    response = _client(make_user("manager")).post(
        URL, {"action": CANCEL, "summary": "x"}, format="json"
    )
    assert response.status_code == 400


def test_managers_see_what_they_can_decide_and_decide_it() -> None:
    requester = make_user("box_office")
    other = _pending(requester)
    refund = services.request_approval(requester, "refund.create", "Refund 5")  # manager cannot
    manager = make_user("manager")
    client = _client(manager)

    to_decide = client.get(URL, {"scope": "to_decide"}).json()
    assert [r["id"] for r in to_decide] == [str(other.pk)]  # not the refund

    approved = client.post(f"{URL}/{other.pk}/approve", {"note": "fine"}, format="json")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["decided_by_email"] == manager.email
    assert client.get(URL, {"scope": "to_decide"}).json() == []

    rejected = _client(make_user("owner")).post(f"{URL}/{refund.pk}/reject", {}, format="json")
    assert rejected.json()["status"] == "rejected"


def test_the_requester_can_cancel_through_the_api() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    response = _client(requester).post(f"{URL}/{approval.pk}/cancel", {}, format="json")
    assert response.json()["status"] == "cancelled"


def test_decision_errors_and_unknown_requests() -> None:
    requester = make_user("box_office")
    approval = _pending(requester)
    assert (
        _client(requester).post(f"{URL}/{approval.pk}/approve", {}, format="json").status_code
        == 400
    )
    assert (
        _client(make_user("manager"))
        .post(f"{URL}/{approval.pk}/cancel", {}, format="json")
        .status_code
        == 400
    )
    missing = "00000000-0000-0000-0000-000000000000"
    assert _client(requester).post(f"{URL}/{missing}/approve", {}, format="json").status_code == 404


def test_an_action_missing_from_the_catalog_is_labelled_by_its_key() -> None:
    from venue_ticketing.approvals.views import ApprovalSerializer

    approval = _pending()
    ApprovalRequest.objects.filter(pk=approval.pk).update(action="retired.action")
    approval.refresh_from_db()
    assert ApprovalSerializer(approval).data["action_label"] == "retired.action"
