"""Rules for roles and permissions."""

from collections.abc import Mapping

from django.db import transaction
from django.utils.text import slugify

from venue_ticketing.accounts.models import User

from .catalog import (
    ACTIONS,
    ACTIONS_BY_KEY,
    ALLOWED,
    NOT_ALLOWED,
    OWNER,
    OWNER_LOCKED_ACTIONS,
    ROLE_TEMPLATES,
    SECOND_STEP_LOCKED_ROLES,
)
from .models import Role, RolePermission


class RoleError(Exception):
    """A change to roles or permissions that the rules do not allow."""


def ensure_builtin_roles() -> None:
    """Create the built-in roles and any permission rows that are missing.

    Safe to run any number of times. Existing rows are never changed, so a tenant's edits
    survive; an action added by a platform release starts at the template's default.
    """
    with transaction.atomic():
        for template in ROLE_TEMPLATES.values():
            role, _ = Role.objects.get_or_create(
                key=template.key,
                defaults={
                    "name": template.name,
                    "description": template.description,
                    "built_in": True,
                    "requires_second_step": template.requires_second_step,
                },
            )
            existing = set(role.permissions.values_list("action", flat=True))
            RolePermission.objects.bulk_create(
                [
                    RolePermission(role=role, action=spec.key, mode=template.default_mode(spec.key))
                    for spec in ACTIONS
                    if spec.key not in existing
                ]
            )


def permissions_of(role: Role) -> dict[str, str]:
    """Return the role's mode for every action, in catalog order.

    Args:
        role: The role to read.

    Returns:
        A map of action key to mode.
    """
    saved = dict(role.permissions.values_list("action", "mode"))
    # An action with no saved row is treated as not allowed: the safe default.
    return {spec.key: saved.get(spec.key, NOT_ALLOWED) for spec in ACTIONS}


def default_mode(role: Role, action: str) -> str | None:
    """The platform default for a built-in role, or None for a role the tenant made.

    Args:
        role: The role to look up.
        action: Permission action name, for example "order.cancel".

    Returns:
        The default mode, or None.
    """
    template = ROLE_TEMPLATES.get(role.key) if role.built_in else None
    return template.default_mode(action) if template else None


def mode_for(user: User, action: str) -> str:
    """The user's mode for an action. Unknown actions and inactive users are not allowed.

    Args:
        user: The user to check.
        action: Permission action name, for example "order.cancel".

    Returns:
        One of allowed, needs_approval or not_allowed.
    """
    if not user.is_active or action not in ACTIONS_BY_KEY:
        return NOT_ALLOWED
    row = RolePermission.objects.filter(role_id=user.role_id, action=action).first()
    return row.mode if row else NOT_ALLOWED


def _check_change(role: Role, action: str, mode: str) -> None:
    """Refuse a permission change that is unknown, invalid or would lock the owner out.

    Args:
        role: The role being changed.
        action: Permission action name, for example "order.cancel".
        mode: The permission mode: allowed, needs_approval or not_allowed.
    """
    spec = ACTIONS_BY_KEY.get(action)
    if spec is None:
        raise RoleError(f"Unknown action: {action}")
    if mode not in spec.valid_modes:
        raise RoleError(f"{spec.label} cannot be set to {mode}.")
    if role.key == OWNER and action in OWNER_LOCKED_ACTIONS and mode != ALLOWED:
        raise RoleError("The owner must always be able to manage staff and roles.")


@transaction.atomic
def set_permissions(role: Role, changes: Mapping[str, str]) -> None:
    """Change several permissions of a role at once, or none at all if any change is refused.

    Args:
        role: The role to change.
        changes: Map of action key to the new mode.
    """
    for action, mode in changes.items():
        _check_change(role, action, mode)
    for action, mode in changes.items():
        RolePermission.objects.update_or_create(role=role, action=action, defaults={"mode": mode})


@transaction.atomic
def reset_permissions(role: Role, action: str | None = None) -> None:
    """Put one action, or the whole role, back to the platform default (built-in roles only).

    Args:
        role: The built-in role to reset.
        action: The action to reset, or None for every action.
    """
    template = ROLE_TEMPLATES.get(role.key) if role.built_in else None
    if template is None:
        raise RoleError("Only the built-in roles have platform defaults to go back to.")
    targets = [action] if action else [spec.key for spec in ACTIONS]
    for key in targets:
        if key not in ACTIONS_BY_KEY:
            raise RoleError(f"Unknown action: {key}")
    for key in targets:
        RolePermission.objects.update_or_create(
            role=role, action=key, defaults={"mode": template.default_mode(key)}
        )
    if not action:
        role.requires_second_step = template.requires_second_step
        role.save(update_fields=["requires_second_step", "updated_at"])


def _unique_key(name: str) -> str:
    """Make a unique slug for a new role.

    Args:
        name: The role name to base the key on.

    Returns:
        A key not used by another role.
    """
    base = slugify(name) or "role"
    key, number = base, 2
    while Role.objects.filter(key=key).exists():
        key = f"{base}-{number}"
        number += 1
    return key


@transaction.atomic
def create_role(name: str, copy_from: Role, requires_second_step: bool | None = None) -> Role:
    """Create a role of the tenant's own by copying an existing one.

    Args:
        name: Name for the new role.
        copy_from: The role whose permissions are copied.
        requires_second_step: Whether people with this role must use a second sign-in step.

    Returns:
        The new role.
    """
    clean = name.strip()
    if not clean:
        raise RoleError("A role needs a name.")
    if Role.objects.filter(name__iexact=clean).exists():
        raise RoleError("A role with that name already exists.")
    role = Role.objects.create(
        key=_unique_key(clean),
        name=clean,
        built_in=False,
        requires_second_step=(
            copy_from.requires_second_step if requires_second_step is None else requires_second_step
        ),
    )
    RolePermission.objects.bulk_create(
        [RolePermission(role=role, action=a, mode=m) for a, m in permissions_of(copy_from).items()]
    )
    return role


@transaction.atomic
def update_role(
    role: Role, name: str | None = None, requires_second_step: bool | None = None
) -> Role:
    """Rename a role or change whether it needs the second sign-in step.

    Args:
        role: The role to change.
        name: New name, or None to keep it.
        requires_second_step: New setting, or None to keep it.

    Returns:
        The updated role.
    """
    if name is not None:
        clean = name.strip()
        if not clean:
            raise RoleError("A role needs a name.")
        if Role.objects.filter(name__iexact=clean).exclude(pk=role.pk).exists():
            raise RoleError("A role with that name already exists.")
        role.name = clean
    if requires_second_step is not None:
        if role.built_in and role.key in SECOND_STEP_LOCKED_ROLES and not requires_second_step:
            raise RoleError("Owners and managers must always use the second sign-in step.")
        role.requires_second_step = requires_second_step
    role.save()
    return role


def delete_role(role: Role) -> None:
    """Delete a role of the tenant's own, if nobody has it.

    Args:
        role: The role to delete; it must be the tenant's own and have no staff.
    """
    if role.built_in:
        raise RoleError("Built-in roles cannot be deleted.")
    if User.objects.filter(role=role).exists():
        raise RoleError("Staff still have this role. Move them to another role first.")
    role.delete()
