"""Roles and their permissions, stored per tenant."""

from django.db import models

from venue_ticketing.core.models import BaseModel

from .catalog import MODES


class Role(BaseModel):
    """A set of permissions that can be given to staff.

    The three built-in roles are created from the platform templates and cannot be deleted.
    A tenant can add roles of its own by copying an existing one.
    """

    key = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=300, blank=True)
    built_in = models.BooleanField(default=False)
    requires_second_step = models.BooleanField(default=False)

    def __str__(self) -> str:
        """Show the role as its name.

        Returns:
            The role's name.
        """
        return self.name


class RolePermission(BaseModel):
    """What one role may do for one action: allowed, needs approval, or not allowed."""

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="permissions")
    action = models.CharField(max_length=80)
    mode = models.CharField(max_length=20, choices=[(mode, mode) for mode in MODES])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["role", "action"], name="one_mode_per_role_action"),
        ]

    def __str__(self) -> str:
        """Show the permission as role, action and mode.

        Returns:
            Role, action and mode as one line.
        """
        return f"{self.role}: {self.action} = {self.mode}"
