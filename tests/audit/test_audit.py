"""Unit tests for the audit log."""

import pytest
from django.db import IntegrityError, InternalError, ProgrammingError, connection, transaction
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from venue_ticketing.audit.models import AuditEntry, AuditImmutableError
from venue_ticketing.audit.services import record

pytestmark = pytest.mark.django_db

AUDIT = "/api/v1/admin/audit"


def test_record_stores_who_what_and_target() -> None:
    user = make_user("manager")

    entry = record(user, "thing.done", "Did a thing", user, {"why": "test"})

    assert entry.actor == user
    assert entry.actor_email == user.email
    assert entry.target_type == "accounts.user"
    assert entry.target_id == str(user.pk)
    assert entry.details == {"why": "test"}
    assert "thing.done" in str(entry)


def test_record_works_without_an_actor_or_target_and_trims_long_summaries() -> None:
    entry = record(None, "system.tick", "x" * 400)
    assert entry.actor is None
    assert entry.actor_email == ""
    assert entry.target_type == ""
    assert len(entry.summary) == 300


def test_entries_cannot_be_changed_or_deleted_from_code() -> None:
    entry = record(None, "a.b", "one")
    entry.summary = "changed"
    with pytest.raises(AuditImmutableError):
        entry.save()
    with pytest.raises(AuditImmutableError):
        entry.delete()


def test_the_database_itself_refuses_edits_and_deletes() -> None:
    entry = record(None, "a.b", "one")
    for sql in (
        "UPDATE audit_auditentry SET summary = 'x' WHERE id = %s",
        "DELETE FROM audit_auditentry WHERE id = %s",
    ):
        with (
            pytest.raises((IntegrityError, InternalError, ProgrammingError)),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(sql, [entry.pk])
    assert AuditEntry.objects.get(pk=entry.pk).summary == "one"


def _owner_client() -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user("owner"))
    return client


def test_the_owner_can_read_and_filter_the_log() -> None:
    ana = make_user("manager", email="ana@example.com")
    record(ana, "order.cancelled", "Cancelled an order")
    record(None, "system.tick", "Tick")
    client = _owner_client()

    everything = client.get(AUDIT).json()["results"]
    assert {e["action"] for e in everything} == {"order.cancelled", "system.tick"}

    by_action = client.get(AUDIT, {"action": "order."}).json()["results"]
    assert [e["action"] for e in by_action] == ["order.cancelled"]
    assert client.get(AUDIT, {"actor": "ANA@example.com"}).json()["count"] == 1
    assert client.get(AUDIT, {"target_type": "nothing"}).json()["count"] == 0
    assert client.get(AUDIT, {"target_id": "nothing"}).json()["count"] == 0


@pytest.mark.parametrize("role", ["manager", "box_office"])
def test_others_cannot_read_the_log_by_default(role: str) -> None:
    client = APIClient()
    client.force_authenticate(make_user(role))
    assert client.get(AUDIT).status_code == 403


def test_role_and_staff_changes_leave_audit_entries() -> None:
    from venue_ticketing.access.models import Role

    client = _owner_client()
    manager = Role.objects.get(key="manager")
    client.patch(
        f"/api/v1/admin/roles/{manager.pk}",
        {"permissions": {"order.cancel": "not_allowed"}},
        format="json",
    )
    created = client.post(
        "/api/v1/admin/roles", {"name": "Lead", "copy_from": str(manager.pk)}, format="json"
    ).json()
    client.post(f"/api/v1/admin/roles/{created['id']}/reset", {}, format="json")  # refused: custom
    client.post(
        f"/api/v1/admin/roles/{manager.pk}/reset", {"action": "order.cancel"}, format="json"
    )
    client.delete(f"/api/v1/admin/roles/{created['id']}")
    client.post(
        "/api/v1/admin/staff/invitations",
        {"email": "new@example.com", "role": str(manager.pk)},
        format="json",
    )
    target = make_user("box_office")
    client.patch(f"/api/v1/admin/staff/{target.pk}", {"is_active": False}, format="json")

    actions = list(AuditEntry.objects.values_list("action", flat=True))

    for expected in (
        "role.updated",
        "role.created",
        "role.reset",
        "role.deleted",
        "staff.invited",
        "staff.updated",
    ):
        assert expected in actions
    updated = AuditEntry.objects.get(action="role.updated")
    assert updated.details["permissions"] == {
        "order.cancel": {"from": "allowed", "to": "not_allowed"}
    }


def test_a_refused_change_leaves_no_audit_entry() -> None:
    from venue_ticketing.access.models import Role

    owner = Role.objects.get(key="owner")
    _owner_client().patch(
        f"/api/v1/admin/roles/{owner.pk}",
        {"permissions": {"role.manage": "not_allowed"}},
        format="json",
    )
    assert not AuditEntry.objects.filter(action="role.updated").exists()
