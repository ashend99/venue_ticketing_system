"""The check that endpoints use to enforce permissions."""

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from .catalog import ALLOWED, NEEDS_APPROVAL
from .services import mode_for

APPROVAL_REQUIRED = "approval_required"


def has_action(action: str) -> type[BasePermission]:
    """Build a permission class for one action.

    * allowed: the request goes ahead.
    * needs approval: refused with the code ``approval_required``, so the caller can raise an
      approval request instead.
    * not allowed (or signed out): refused.

    Args:
        action: The permission action key.

    Returns:
        A permission class that only lets allowed roles through; needs-approval roles get an
        approval-required error.
    """

    class HasAction(BasePermission):
        """Checks the signed-in user's role for the action."""

        def has_permission(self, request: Request, view: APIView) -> bool:
            """Check the signed-in user's mode for the action.

            Args:
                request: The incoming DRF request.
                view: The view being accessed.

            Returns:
                True when the action is allowed for the user.
            """
            if not request.user or not request.user.is_authenticated:
                return False
            mode = mode_for(request.user, action)
            if mode == ALLOWED:
                return True
            if mode == NEEDS_APPROVAL:
                raise PermissionDenied(
                    "This action needs a manager's approval.", code=APPROVAL_REQUIRED
                )
            return False

    HasAction.__name__ = f"HasAction[{action}]"
    return HasAction
