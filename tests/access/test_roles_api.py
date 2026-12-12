"""Unit tests for the role management endpoints."""

from typing import Any
from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from venue_ticketing.access.catalog import ACTIONS
from venue_ticketing.access.models import Role
from venue_ticketing.access.services import permissions_of

pytestmark = pytest.mark.django_db

ROLES = "/api/v1/admin/roles"


def _client(role: str = "owner") -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


def _role(key: str) -> Role:
    return Role.objects.get(key=key)


def test_the_owner_sees_the_catalog_and_every_role() -> None:
    response = _client().get(ROLES)

    assert response.status_code == 200
    body = response.json()
    assert len(body["actions"]) == len(ACTIONS)
    assert {role["key"] for role in body["roles"]} == {"owner", "manager", "box_office"}
    cell = next(r for r in body["roles"] if r["key"] == "box_office")["permissions"]["order.cancel"]
    assert cell == {"mode": "needs_approval", "default": "needs_approval", "edited": False}


def test_edited_cells_are_marked() -> None:
    client = _client()
    box = _role("box_office")
    client.patch(f"{ROLES}/{box.pk}", {"permissions": {"order.cancel": "allowed"}}, format="json")

    roles = {r["key"]: r for r in client.get(ROLES).json()["roles"]}
    cell = roles["box_office"]["permissions"]["order.cancel"]
    assert cell == {"mode": "allowed", "default": "needs_approval", "edited": True}
    assert roles["box_office"]["user_count"] == 0


@pytest.mark.parametrize("role", ["manager", "box_office"])
def test_only_people_allowed_role_management_can_use_the_endpoints(role: str) -> None:
    client = _client(role)
    assert client.get(ROLES).status_code == 403
    assert client.post(ROLES, {}, format="json").status_code == 403
    assert client.patch(f"{ROLES}/{_role('manager').pk}", {}, format="json").status_code == 403


def test_signed_out_requests_are_refused() -> None:
    assert APIClient().get(ROLES).status_code in (401, 403)


def test_a_role_can_be_created_by_copying() -> None:
    client = _client()
    response = client.post(
        ROLES, {"name": "Supervisor", "copy_from": str(_role("manager").pk)}, format="json"
    )

    assert response.status_code == 201
    assert response.json()["name"] == "Supervisor"
    assert response.json()["built_in"] is False


def test_creating_a_role_with_a_taken_name_is_refused() -> None:
    response = _client().post(
        ROLES, {"name": "manager", "copy_from": str(_role("manager").pk)}, format="json"
    )
    assert response.status_code == 400


def test_permissions_can_be_changed_in_one_request() -> None:
    box = _role("box_office")
    response = _client().patch(
        f"{ROLES}/{box.pk}",
        {
            "name": "Counter",
            "permissions": {"order.cancel": "allowed", "refund.create": "not_allowed"},
        },
        format="json",
    )

    assert response.status_code == 200
    saved = permissions_of(box)
    assert (saved["order.cancel"], saved["refund.create"]) == ("allowed", "not_allowed")
    box.refresh_from_db()
    assert box.name == "Counter"


def test_a_refused_change_leaves_everything_unchanged() -> None:
    box = _role("box_office")
    response = _client().patch(
        f"{ROLES}/{box.pk}",
        {"permissions": {"order.cancel": "allowed", "order.view": "needs_approval"}},
        format="json",
    )

    assert response.status_code == 400
    assert permissions_of(box)["order.cancel"] == "needs_approval"


def test_the_owner_cannot_be_locked_out_through_the_api() -> None:
    owner = _role("owner")
    response = _client().patch(
        f"{ROLES}/{owner.pk}", {"permissions": {"role.manage": "not_allowed"}}, format="json"
    )
    assert response.status_code == 400
    assert permissions_of(owner)["role.manage"] == "allowed"


def test_bad_modes_are_rejected_by_validation() -> None:
    response = _client().patch(
        f"{ROLES}/{_role('manager').pk}", {"permissions": {"order.cancel": "banana"}}, format="json"
    )
    assert response.status_code == 400


def test_a_role_can_be_reset_to_the_platform_default() -> None:
    client = _client()
    box = _role("box_office")
    client.patch(f"{ROLES}/{box.pk}", {"permissions": {"order.cancel": "allowed"}}, format="json")

    response = client.post(f"{ROLES}/{box.pk}/reset", {"action": "order.cancel"}, format="json")

    assert response.status_code == 200
    assert permissions_of(box)["order.cancel"] == "needs_approval"
    assert client.post(f"{ROLES}/{box.pk}/reset", {}, format="json").status_code == 200


def test_resetting_a_custom_role_is_refused() -> None:
    client = _client()
    created: Any = client.post(
        ROLES, {"name": "Supervisor", "copy_from": str(_role("manager").pk)}, format="json"
    ).json()
    assert client.post(f"{ROLES}/{created['id']}/reset", {}, format="json").status_code == 400


def test_a_custom_role_can_be_deleted_but_not_a_built_in_one() -> None:
    client = _client()
    created: Any = client.post(
        ROLES, {"name": "Supervisor", "copy_from": str(_role("manager").pk)}, format="json"
    ).json()

    assert client.delete(f"{ROLES}/{created['id']}").status_code == 204
    assert client.delete(f"{ROLES}/{_role('manager').pk}").status_code == 400


def test_unknown_roles_give_not_found() -> None:
    client = _client()
    missing = uuid4()
    assert client.patch(f"{ROLES}/{missing}", {}, format="json").status_code == 404
    assert client.delete(f"{ROLES}/{missing}").status_code == 404
    assert client.post(f"{ROLES}/{missing}/reset", {}, format="json").status_code == 404


def test_a_request_can_change_only_the_name() -> None:
    box = _role("box_office")
    response = _client().patch(f"{ROLES}/{box.pk}", {"name": "Counter"}, format="json")
    assert response.status_code == 200
    assert permissions_of(box)["order.cancel"] == "needs_approval"
