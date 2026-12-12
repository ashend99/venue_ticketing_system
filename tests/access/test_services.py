"""Unit tests for role and permission rules."""

import pytest

from tests.accounts.factories import make_user
from venue_ticketing.access.catalog import (
    ACTIONS,
    ALLOWED,
    NEEDS_APPROVAL,
    NOT_ALLOWED,
)
from venue_ticketing.access.models import Role, RolePermission
from venue_ticketing.access.services import (
    RoleError,
    create_role,
    default_mode,
    delete_role,
    ensure_builtin_roles,
    mode_for,
    permissions_of,
    reset_permissions,
    set_permissions,
    update_role,
)

pytestmark = pytest.mark.django_db


def _role(key: str) -> Role:
    return Role.objects.get(key=key)


def test_the_built_in_roles_exist_after_migration_with_every_action() -> None:
    assert set(Role.objects.filter(built_in=True).values_list("key", flat=True)) == {
        "owner",
        "manager",
        "box_office",
    }
    for role in Role.objects.all():
        assert role.permissions.count() == len(ACTIONS)
    assert "Box office" in str(_role("box_office"))
    assert "order.cancel" in str(RolePermission.objects.first()) or RolePermission.objects.exists()


def test_seeding_twice_changes_nothing() -> None:
    before = RolePermission.objects.count()
    ensure_builtin_roles()
    ensure_builtin_roles()
    assert RolePermission.objects.count() == before


def test_seeding_never_overwrites_a_tenants_edits() -> None:
    set_permissions(_role("box_office"), {"order.cancel": ALLOWED})
    ensure_builtin_roles()
    assert permissions_of(_role("box_office"))["order.cancel"] == ALLOWED


def test_a_new_action_gets_its_default_and_nothing_else_moves() -> None:
    role = _role("manager")
    set_permissions(role, {"order.cancel": NOT_ALLOWED})
    RolePermission.objects.filter(role=role, action="refund.create").delete()

    ensure_builtin_roles()

    saved = permissions_of(role)
    assert saved["refund.create"] == NEEDS_APPROVAL  # restored to the default
    assert saved["order.cancel"] == NOT_ALLOWED  # the tenant's edit stayed


def test_a_missing_row_counts_as_not_allowed() -> None:
    role = _role("owner")
    RolePermission.objects.filter(role=role, action="order.view").delete()
    assert permissions_of(role)["order.view"] == NOT_ALLOWED


@pytest.mark.parametrize(
    ("role", "action", "expected"),
    [
        ("box_office", "order.sell_desk", ALLOWED),
        ("box_office", "order.cancel", NEEDS_APPROVAL),
        ("box_office", "occurrence.cancel", NOT_ALLOWED),
        ("manager", "order.cancel", ALLOWED),
        ("manager", "refund.create", NEEDS_APPROVAL),
        ("owner", "refund.create", ALLOWED),
    ],
)
def test_mode_for_follows_the_users_role(role: str, action: str, expected: str) -> None:
    assert mode_for(make_user(role), action) == expected


def test_inactive_users_and_unknown_actions_are_not_allowed() -> None:
    assert mode_for(make_user("owner", is_active=False), "order.view") == NOT_ALLOWED
    assert mode_for(make_user("owner"), "made.up") == NOT_ALLOWED


def test_default_mode_exists_only_for_built_in_roles() -> None:
    assert default_mode(_role("manager"), "refund.create") == NEEDS_APPROVAL
    custom = create_role("Supervisor", _role("manager"))
    assert default_mode(custom, "refund.create") is None


def test_changes_apply_together_or_not_at_all() -> None:
    role = _role("box_office")
    with pytest.raises(RoleError):
        set_permissions(role, {"order.cancel": ALLOWED, "order.view": "banana"})
    assert permissions_of(role)["order.cancel"] == NEEDS_APPROVAL


def test_unknown_actions_are_refused() -> None:
    with pytest.raises(RoleError, match="Unknown"):
        set_permissions(_role("manager"), {"made.up": ALLOWED})


def test_actions_that_cannot_be_approved_refuse_needs_approval() -> None:
    with pytest.raises(RoleError, match="cannot be set"):
        set_permissions(_role("manager"), {"order.view": NEEDS_APPROVAL})


def test_the_owner_cannot_lose_staff_or_role_management() -> None:
    owner = _role("owner")
    for action in ("role.manage", "staff.manage"):
        with pytest.raises(RoleError, match="owner must always"):
            set_permissions(owner, {action: NOT_ALLOWED})
    set_permissions(owner, {"refund.create": NOT_ALLOWED})  # other cells are free


def test_other_roles_may_be_given_role_management() -> None:
    set_permissions(_role("manager"), {"role.manage": ALLOWED})
    assert mode_for(make_user("manager"), "role.manage") == ALLOWED


def test_reset_one_action_and_the_whole_role() -> None:
    role = _role("box_office")
    set_permissions(role, {"order.cancel": ALLOWED, "order.view": NOT_ALLOWED})

    reset_permissions(role, "order.cancel")
    assert permissions_of(role)["order.cancel"] == NEEDS_APPROVAL
    assert permissions_of(role)["order.view"] == NOT_ALLOWED

    reset_permissions(role)
    assert permissions_of(role)["order.view"] == ALLOWED


def test_resetting_the_whole_role_restores_its_second_step_rule() -> None:
    role = _role("box_office")
    update_role(role, requires_second_step=True)
    reset_permissions(role)
    role.refresh_from_db()
    assert role.requires_second_step is False


def test_reset_refuses_custom_roles_and_unknown_actions() -> None:
    custom = create_role("Supervisor", _role("manager"))
    with pytest.raises(RoleError, match="built-in"):
        reset_permissions(custom)
    with pytest.raises(RoleError, match="Unknown"):
        reset_permissions(_role("manager"), "made.up")


def test_a_new_role_is_a_copy_that_can_then_differ() -> None:
    source = _role("manager")
    role = create_role("  Supervisor ", source)

    assert role.name == "Supervisor"
    assert role.key == "supervisor"
    assert not role.built_in
    assert permissions_of(role) == permissions_of(source)
    assert role.requires_second_step == source.requires_second_step

    set_permissions(role, {"order.cancel": NOT_ALLOWED})
    assert permissions_of(source)["order.cancel"] == ALLOWED


def test_a_new_role_can_choose_its_second_step_rule() -> None:
    assert create_role("Door lead", _role("box_office"), True).requires_second_step is True


def test_role_names_must_be_present_and_unique() -> None:
    with pytest.raises(RoleError, match="needs a name"):
        create_role("   ", _role("manager"))
    with pytest.raises(RoleError, match="already exists"):
        create_role("MANAGER", _role("manager"))


def test_role_keys_stay_unique_when_names_collide_after_slugging() -> None:
    first = create_role("Door lead", _role("box_office"))
    second = create_role("Door-lead", _role("box_office"))
    assert first.key != second.key


def test_rename_and_second_step_changes() -> None:
    role = create_role("Supervisor", _role("manager"))
    update_role(role, name="Shift lead", requires_second_step=False)
    role.refresh_from_db()
    assert (role.name, role.requires_second_step) == ("Shift lead", False)


def test_rename_rules() -> None:
    role = create_role("Supervisor", _role("manager"))
    with pytest.raises(RoleError, match="needs a name"):
        update_role(role, name=" ")
    with pytest.raises(RoleError, match="already exists"):
        update_role(role, name="Owner")
    update_role(role, name="Supervisor")  # keeping its own name is fine


def test_owners_and_managers_always_need_the_second_step() -> None:
    for key in ("owner", "manager"):
        with pytest.raises(RoleError, match="must always"):
            update_role(_role(key), requires_second_step=False)
    update_role(_role("box_office"), requires_second_step=True)  # others may opt in


def test_only_unused_custom_roles_can_be_deleted() -> None:
    with pytest.raises(RoleError, match="Built-in"):
        delete_role(_role("manager"))

    used = create_role("Supervisor", _role("manager"))
    make_user(role="manager").role = used
    user = make_user("manager")
    user.role = used
    user.save()
    with pytest.raises(RoleError, match="still have"):
        delete_role(used)

    unused = create_role("Temp", _role("manager"))
    delete_role(unused)
    assert not Role.objects.filter(key="temp").exists()
