"""The list of things staff can do, and the platform's starting permissions for each role.

This file is the platform default. Each tenant gets its own copy in the database at setup and
edits that copy; later changes here never alter a tenant's saved permissions. A new action
added here starts at its default for each built-in role.
"""

from dataclasses import dataclass

ALLOWED = "allowed"
NEEDS_APPROVAL = "needs_approval"
NOT_ALLOWED = "not_allowed"
MODES = (ALLOWED, NEEDS_APPROVAL, NOT_ALLOWED)

OWNER = "owner"
MANAGER = "manager"
BOX_OFFICE = "box_office"

_A, _N, _X = ALLOWED, NEEDS_APPROVAL, NOT_ALLOWED


@dataclass(frozen=True)
class ActionSpec:
    """One thing staff can do."""

    key: str
    label: str
    group: str
    # Only some actions can be set to "needs approval". Others are simply allowed or not.
    approvable: bool
    box_office: str
    manager: str
    owner: str

    @property
    def valid_modes(self) -> tuple[str, ...]:
        """The modes a tenant may choose for this action.

        Returns:
            The allowed mode names.
        """
        return MODES if self.approvable else (ALLOWED, NOT_ALLOWED)


# key, label, group, approvable, box office, manager, owner
_ROWS = [
    ("order.view", "Find and view orders", "Orders", False, _A, _A, _A),
    ("order.resend", "Resend tickets", "Orders", False, _A, _A, _A),
    ("order.correct_email", "Correct an order's email", "Orders", True, _N, _A, _A),
    ("order.change_seat", "Change a buyer's seat", "Orders", True, _N, _A, _A),
    ("order.cancel", "Cancel tickets", "Orders", True, _N, _A, _A),
    ("order.waive_difference", "Waive a price difference", "Orders", True, _N, _N, _A),
    ("refund.create", "Refund", "Refunds", True, _N, _N, _A),
    ("order.sell_desk", "Sell at the desk or by phone", "Sales", False, _A, _A, _A),
    ("order.complimentary", "Give free tickets", "Sales", True, _N, _N, _A),
    ("order.discount", "Change the price on a sale", "Sales", True, _N, _N, _A),
    ("reservation.convert", "Convert a reservation to tickets", "Reservations", True, _A, _A, _A),
    ("reservation.create", "Reserve seats", "Reservations", True, _N, _A, _A),
    ("reservation.release", "Release a reservation", "Reservations", True, _N, _A, _A),
    ("seat.mark_out_of_service", "Mark a seat out of service", "Seats", True, _A, _A, _A),
    ("seat.block", "Block or release seats", "Seats", True, _N, _A, _A),
    ("occurrence.open_staff_sales", "Open staff sales early", "Showings", True, _N, _A, _A),
    ("occurrence.cancel", "Cancel a showing or an event", "Showings", True, _X, _N, _A),
    ("event.delete", "Delete a published event", "Showings", True, _X, _N, _A),
    ("occurrence.postpone", "Postpone a showing", "Showings", True, _X, _N, _A),
    ("ticket.admit_manual", "Admit by hand with a reason", "Entry", False, _A, _A, _A),
    ("scanner.manage", "Manage scanner devices", "Entry", False, _X, _A, _A),
    ("report.view_sales", "See sales and income", "Reports", False, _X, _A, _A),
    ("report.export", "Export reports", "Reports", False, _X, _A, _A),
    ("central.view", "See all tenants (central admin)", "Central admin", False, _X, _X, _A),
    (
        "central.manage",
        "Manage tenants and releases (central admin)",
        "Central admin",
        False,
        _X,
        _X,
        _A,
    ),
    ("report.export_contacts", "Export buyers' contact details", "Reports", True, _X, _N, _A),
    ("event.manage", "Create and change events and showings", "Setup", False, _X, _A, _A),
    ("layout.manage", "Manage rooms and layouts", "Setup", False, _X, _A, _A),
    ("staff.manage", "Invite and manage staff", "Administration", False, _X, _X, _A),
    ("role.manage", "Change role permissions", "Administration", False, _X, _X, _A),
    ("settings.manage", "Change tenant settings", "Administration", False, _X, _X, _A),
    ("audit.view", "See the audit log", "Administration", False, _X, _X, _A),
]

ACTIONS: tuple[ActionSpec, ...] = tuple(ActionSpec(*row) for row in _ROWS)
ACTIONS_BY_KEY: dict[str, ActionSpec] = {spec.key: spec for spec in ACTIONS}

# Actions the owner role must always keep, so a tenant can never lock itself out.
OWNER_LOCKED_ACTIONS = frozenset({"role.manage", "staff.manage"})


@dataclass(frozen=True)
class RoleTemplate:
    """A built-in role as the platform ships it."""

    key: str
    name: str
    description: str
    requires_second_step: bool

    def default_mode(self, action_key: str) -> str:
        """The starting mode of an action for this role.

        Args:
            action_key: The permission action key.

        Returns:
            The default mode name.
        """
        spec = ACTIONS_BY_KEY[action_key]
        return {BOX_OFFICE: spec.box_office, MANAGER: spec.manager, OWNER: spec.owner}[self.key]


ROLE_TEMPLATES: dict[str, RoleTemplate] = {
    OWNER: RoleTemplate(OWNER, "Owner", "Full control of the account.", True),
    MANAGER: RoleTemplate(MANAGER, "Manager", "Runs events, staff and approvals.", True),
    BOX_OFFICE: RoleTemplate(BOX_OFFICE, "Box office", "Sells and looks after orders.", False),
}
# Built-in roles whose second sign-in step may not be switched off.
SECOND_STEP_LOCKED_ROLES = frozenset({OWNER, MANAGER})
