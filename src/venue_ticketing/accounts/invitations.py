"""Inviting staff and accepting an invitation."""

import hashlib
import secrets
from datetime import datetime, timedelta

from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils import timezone

from .models import Invitation, User

DEFAULT_INVITATION_DAYS = 7


class AlreadyStaffError(Exception):
    """A user with that email already exists."""


class InvalidInvitationError(Exception):
    """The invitation link is unknown, expired or already used (one error for all three)."""


def _hash_token(token: str) -> str:
    """Hash the secret link value. It is long and random, so plain SHA-256 is enough."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_invitation(
    email: str,
    name: str = "",
    invited_by: User | None = None,
    second_step_required: bool = False,
    now: datetime | None = None,
    days: int = DEFAULT_INVITATION_DAYS,
) -> tuple[Invitation, str]:
    """Create an invitation and return it with the secret token to put in the emailed link.

    An older unused invitation for the same email is withdrawn, so only the newest link works.
    """
    moment = now or timezone.now()
    clean_email = email.strip().lower()
    if User.objects.filter(email=clean_email).exists():
        raise AlreadyStaffError(clean_email)

    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        Invitation.objects.filter(email=clean_email, accepted_at__isnull=True).delete()
        invitation = Invitation.objects.create(
            email=clean_email,
            name=name.strip(),
            token_hash=_hash_token(token),
            invited_by=invited_by,
            second_step_required=second_step_required,
            expires_at=moment + timedelta(days=days),
        )
    return invitation, token


@transaction.atomic
def accept_invitation(
    token: str, password: str, name: str = "", now: datetime | None = None
) -> User:
    """Turn a valid invitation into a staff account with the chosen password.

    Raises ``InvalidInvitationError`` for a bad link and ``ValidationError`` (from Django's
    password rules) for a weak password. The invitation is used up in the same transaction.
    """
    moment = now or timezone.now()
    invitation = (
        Invitation.objects.select_for_update()
        .filter(token_hash=_hash_token(token), accepted_at__isnull=True)
        .first()
    )
    if invitation is None or invitation.expires_at <= moment:
        raise InvalidInvitationError
    if User.objects.filter(email=invitation.email).exists():
        raise InvalidInvitationError

    validate_password(password)
    user = User.objects.create_user(
        invitation.email,
        password,
        name=name.strip() or invitation.name,
        second_step_required=invitation.second_step_required,
    )
    invitation.accepted_at = moment
    invitation.save(update_fields=["accepted_at", "updated_at"])
    return user
