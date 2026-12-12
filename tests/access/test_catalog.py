"""Unit tests for the platform's starting permissions (the agreed default table)."""

import pytest

from venue_ticketing.access import catalog
from venue_ticketing.access.catalog import (
    ACTIONS,
    ACTIONS_BY_KEY,
    ALLOWED,
    BOX_OFFICE,
    MANAGER,
    NEEDS_APPROVAL,
    NOT_ALLOWED,
    OWNER,
    ROLE_TEMPLATES,
)


def test_every_action_key_is_unique() -> None:
    keys = [spec.key for spec in ACTIONS]
    assert len(keys) == len(set(keys))


def test_every_default_is_a_valid_mode_for_its_action() -> None:
    for template in ROLE_TEMPLATES.values():
        for spec in ACTIONS:
            assert template.default_mode(spec.key) in spec.valid_modes, (template.key, spec.key)


def test_actions_that_cannot_be_approved_are_never_set_to_needs_approval_by_default() -> None:
    for spec in ACTIONS:
        if not spec.approvable:
            assert NEEDS_APPROVAL not in spec.valid_modes
            assert NEEDS_APPROVAL not in (spec.box_office, spec.manager, spec.owner)


def test_the_owner_may_do_everything_by_default() -> None:
    assert {spec.owner for spec in ACTIONS} == {ALLOWED}


@pytest.mark.parametrize(
    ("action", "box_office", "manager", "owner"),
    [
        ("order.sell_desk", ALLOWED, ALLOWED, ALLOWED),
        ("order.view", ALLOWED, ALLOWED, ALLOWED),
        ("order.resend", ALLOWED, ALLOWED, ALLOWED),
        ("ticket.admit_manual", ALLOWED, ALLOWED, ALLOWED),
        ("seat.mark_out_of_service", ALLOWED, ALLOWED, ALLOWED),
        ("reservation.convert", ALLOWED, ALLOWED, ALLOWED),
        ("order.correct_email", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("order.change_seat", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("order.cancel", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("refund.create", NEEDS_APPROVAL, NEEDS_APPROVAL, ALLOWED),
        ("order.complimentary", NEEDS_APPROVAL, NEEDS_APPROVAL, ALLOWED),
        ("order.discount", NEEDS_APPROVAL, NEEDS_APPROVAL, ALLOWED),
        ("order.waive_difference", NEEDS_APPROVAL, NEEDS_APPROVAL, ALLOWED),
        ("reservation.create", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("reservation.release", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("seat.block", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("occurrence.open_staff_sales", NEEDS_APPROVAL, ALLOWED, ALLOWED),
        ("occurrence.cancel", NOT_ALLOWED, NEEDS_APPROVAL, ALLOWED),
        ("occurrence.postpone", NOT_ALLOWED, NEEDS_APPROVAL, ALLOWED),
        ("report.view_sales", NOT_ALLOWED, ALLOWED, ALLOWED),
        ("report.export", NOT_ALLOWED, ALLOWED, ALLOWED),
        ("report.export_contacts", NOT_ALLOWED, NEEDS_APPROVAL, ALLOWED),
    ],
)
def test_defaults_match_the_agreed_table(
    action: str, box_office: str, manager: str, owner: str
) -> None:
    assert ROLE_TEMPLATES[BOX_OFFICE].default_mode(action) == box_office
    assert ROLE_TEMPLATES[MANAGER].default_mode(action) == manager
    assert ROLE_TEMPLATES[OWNER].default_mode(action) == owner


def test_only_owners_manage_staff_roles_and_settings_by_default() -> None:
    for action in ("staff.manage", "role.manage", "settings.manage"):
        assert ROLE_TEMPLATES[OWNER].default_mode(action) == ALLOWED
        assert ROLE_TEMPLATES[MANAGER].default_mode(action) == NOT_ALLOWED
        assert ROLE_TEMPLATES[BOX_OFFICE].default_mode(action) == NOT_ALLOWED


def test_owners_and_managers_need_the_second_step_but_box_office_does_not() -> None:
    assert ROLE_TEMPLATES[OWNER].requires_second_step
    assert ROLE_TEMPLATES[MANAGER].requires_second_step
    assert not ROLE_TEMPLATES[BOX_OFFICE].requires_second_step


def test_locked_owner_actions_exist() -> None:
    assert set(ACTIONS_BY_KEY) >= catalog.OWNER_LOCKED_ACTIONS


def test_valid_modes_depend_on_whether_approval_makes_sense() -> None:
    assert ACTIONS_BY_KEY["order.cancel"].valid_modes == catalog.MODES
    assert ACTIONS_BY_KEY["role.manage"].valid_modes == (ALLOWED, NOT_ALLOWED)
