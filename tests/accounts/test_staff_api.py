"""Unit tests for staff management and the first-owner command."""

from typing import Any
from uuid import uuid4

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from venue_ticketing.access.catalog import ACTIONS
from venue_ticketing.access.models import Role, RolePermission
from venue_ticketing.accounts.models import Invitation, User

pytestmark = pytest.mark.django_db

STAFF = "/api/v1/admin/staff"


def _client(user: User | None = None, role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(user or make_user(role))
    return client


def _role_id(key: str) -> str:
    return str(Role.objects.get(key=key).pk)


@pytest.mark.parametrize("role", ["manager", "box_office"])
def test_only_people_allowed_staff_management_can_use_the_endpoints(role: str) -> None:
    client = _client(role=role)
    assert client.get(STAFF).status_code == 403
    assert client.post(f"{STAFF}/invitations", {}, format="json").status_code == 403
    assert client.patch(f"{STAFF}/{uuid4()}", {}, format="json").status_code == 403


def test_the_list_shows_staff_and_pending_invitations() -> None:
    owner = make_user("owner")
    make_user("box_office", email="ana@example.com")
    client = _client(owner)
    client.post(
        f"{STAFF}/invitations",
        {"email": "new@example.com", "role": _role_id("manager")},
        format="json",
    )

    body = client.get(STAFF).json()

    assert {s["email"] for s in body["staff"]} == {owner.email, "ana@example.com"}
    ana = next(s for s in body["staff"] if s["email"] == "ana@example.com")
    assert (ana["role"], ana["role_name"], ana["has_authenticator"]) == (
        "box_office",
        "Box office",
        False,
    )
    assert [i["email"] for i in body["invitations"]] == ["new@example.com"]


def test_inviting_creates_an_invitation_and_emails_the_link() -> None:
    owner = make_user("owner")

    response = _client(owner).post(
        f"{STAFF}/invitations",
        {"email": "New@Example.com", "name": "Nimal", "role": _role_id("manager")},
        format="json",
    )

    assert response.status_code == 201
    invitation = Invitation.objects.get()
    assert invitation.invited_by == owner
    assert invitation.role.key == "manager"
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["new@example.com"]
    assert "accept-invitation?token=" in message.body
    assert "Manager" in message.body
    token = message.body.split("token=")[1].split()[0]
    assert token not in invitation.token_hash


def test_the_emailed_link_really_creates_an_account() -> None:
    _client().post(
        f"{STAFF}/invitations",
        {"email": "new@example.com", "role": _role_id("manager")},
        format="json",
    )
    token = mail.outbox[0].body.split("token=")[1].split()[0]

    response = APIClient().post(
        "/api/v1/auth/invitations/accept",
        {"token": token, "password": "a-long-and-unusual-passphrase"},
        format="json",
    )

    assert response.status_code == 201
    assert User.objects.get(email="new@example.com").role.key == "manager"


def test_inviting_an_existing_person_is_refused() -> None:
    make_user("box_office", email="ana@example.com")
    response = _client().post(
        f"{STAFF}/invitations",
        {"email": "ana@example.com", "role": _role_id("manager")},
        format="json",
    )
    assert response.status_code == 409
    assert mail.outbox == []


def test_a_role_can_be_changed() -> None:
    target = make_user("box_office")
    response = _client().patch(f"{STAFF}/{target.pk}", {"role": _role_id("manager")}, format="json")
    assert response.status_code == 200
    target.refresh_from_db()
    assert target.role.key == "manager"


def test_a_person_can_be_switched_off_and_on() -> None:
    target = make_user("box_office")
    client = _client()
    client.patch(f"{STAFF}/{target.pk}", {"is_active": False}, format="json")
    target.refresh_from_db()
    assert not target.is_active
    client.patch(f"{STAFF}/{target.pk}", {"is_active": True}, format="json")
    target.refresh_from_db()
    assert target.is_active


def test_nobody_can_change_their_own_role_or_access() -> None:
    owner = make_user("owner")
    response = _client(owner).patch(
        f"{STAFF}/{owner.pk}", {"role": _role_id("box_office")}, format="json"
    )
    assert response.status_code == 400
    owner.refresh_from_db()
    assert owner.role.key == "owner"


def _staff_admin() -> User:
    """Someone who can manage staff without being an owner (a custom role)."""
    role = Role.objects.create(key="staff-admin", name="Staff admin", requires_second_step=True)
    RolePermission.objects.create(role=role, action="staff.manage", mode="allowed")
    admin = make_user("box_office")
    admin.role = role
    admin.save()
    return admin


def test_the_last_active_owner_cannot_be_demoted_or_switched_off() -> None:
    only_owner = make_user("owner")
    client = _client(_staff_admin())

    demote = client.patch(f"{STAFF}/{only_owner.pk}", {"role": _role_id("manager")}, format="json")
    switch_off = client.patch(f"{STAFF}/{only_owner.pk}", {"is_active": False}, format="json")

    assert demote.status_code == switch_off.status_code == 400
    only_owner.refresh_from_db()
    assert only_owner.is_active and only_owner.role.key == "owner"


def test_an_owner_can_be_demoted_when_another_active_owner_remains() -> None:
    first, second = make_user("owner"), make_user("owner")
    client = _client(_staff_admin())

    assert (
        client.patch(f"{STAFF}/{first.pk}", {"is_active": False}, format="json").status_code == 200
    )
    assert (
        client.patch(f"{STAFF}/{second.pk}", {"is_active": False}, format="json").status_code == 400
    )


def test_unknown_staff_give_not_found() -> None:
    assert _client().patch(f"{STAFF}/{uuid4()}", {}, format="json").status_code == 404


def test_create_owner_command_makes_an_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OWNER_PASSWORD", "a-long-and-unusual-passphrase")
    call_command("create_owner", "--email", "Boss@Example.com", "--name", "Boss")

    owner = User.objects.get(email="boss@example.com")
    assert owner.role.key == "owner"
    assert owner.check_password("a-long-and-unusual-passphrase")


def test_create_owner_refuses_duplicates_and_weak_passwords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OWNER_PASSWORD", "12345678")
    with pytest.raises(CommandError):
        call_command("create_owner", "--email", "boss@example.com")
    assert not User.objects.exists()

    make_user("owner", email="boss@example.com")
    monkeypatch.setenv("OWNER_PASSWORD", "a-long-and-unusual-passphrase")
    with pytest.raises(CommandError, match="already exists"):
        call_command("create_owner", "--email", "boss@example.com")


def test_create_owner_prompts_when_no_password_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OWNER_PASSWORD", raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "a-long-and-unusual-passphrase")
    call_command("create_owner", "--email", "boss@example.com")
    assert User.objects.filter(email="boss@example.com").exists()


def test_me_includes_the_role_and_every_permission() -> None:
    user: Any = make_user("box_office")
    client = APIClient()
    client.force_authenticate(user)

    body = client.get("/api/v1/auth/me").json()

    assert body["role"] == {"key": "box_office", "name": "Box office"}
    assert body["permissions"]["order.sell_desk"] == "allowed"
    assert body["permissions"]["order.cancel"] == "needs_approval"
    assert body["permissions"]["report.view_sales"] == "not_allowed"
    assert len(body["permissions"]) == len(ACTIONS)
