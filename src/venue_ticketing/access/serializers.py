"""API representations for roles."""

from typing import Any

from rest_framework import serializers

from .catalog import ACTIONS, MODES
from .models import Role
from .services import default_mode, permissions_of


class ActionSerializer(serializers.Serializer[Any]):
    """One action in the catalog."""

    key = serializers.CharField()
    label = serializers.CharField()  # type: ignore[assignment]
    group = serializers.CharField()
    valid_modes = serializers.ListField(child=serializers.CharField())


class PermissionCellSerializer(serializers.Serializer[Any]):
    """A role's mode for one action, with its platform default."""

    mode = serializers.CharField()
    default = serializers.CharField(allow_null=True)
    edited = serializers.BooleanField()


class RoleSerializer(serializers.ModelSerializer[Role]):
    """A role with its full permission table."""

    user_count = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = [
            "id",
            "key",
            "name",
            "built_in",
            "requires_second_step",
            "user_count",
            "permissions",
        ]
        read_only_fields = fields

    def get_user_count(self, role: Role) -> int:
        """How many staff have this role.

        Args:
            role: The role being serialised.

        Returns:
            Number of staff with the role.
        """
        return role.users.count()

    def get_permissions(self, role: Role) -> dict[str, dict[str, Any]]:
        """Each action's mode, platform default, and whether the tenant changed it.

        Args:
            role: The role being serialised.

        Returns:
            A map of action key to its mode, default and changed flag.
        """
        cells = {}
        for action, mode in permissions_of(role).items():
            default = default_mode(role, action)
            cells[action] = {
                "mode": mode,
                "default": default,
                "edited": default not in (None, mode),
            }
        return cells


class RoleCreateSerializer(serializers.Serializer[Any]):
    """Create a role by copying another."""

    name = serializers.CharField(max_length=100)
    copy_from = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    requires_second_step = serializers.BooleanField(required=False)


class RoleUpdateSerializer(serializers.Serializer[Any]):
    """Change a role's name, second-step rule or permissions."""

    name = serializers.CharField(max_length=100, required=False)
    requires_second_step = serializers.BooleanField(required=False)
    permissions = serializers.DictField(
        child=serializers.ChoiceField(choices=list(MODES)), required=False
    )


class RoleResetSerializer(serializers.Serializer[Any]):
    """Go back to the platform default for one action, or for everything."""

    action = serializers.ChoiceField(choices=[spec.key for spec in ACTIONS], required=False)


class RoleListSerializer(serializers.Serializer[Any]):
    """The roles together with the action catalog the screen needs."""

    actions = ActionSerializer(many=True)
    roles = RoleSerializer(many=True)
