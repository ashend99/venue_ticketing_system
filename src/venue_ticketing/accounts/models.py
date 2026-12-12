"""Staff accounts."""

from datetime import datetime, timedelta
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone

from venue_ticketing.core.models import BaseModel


class UserManager(BaseUserManager["User"]):
    """Creates staff users. There is no public sign-up: staff are invited or created by command."""

    def create_user(self, email: str, password: str | None, role: Any, **extra: Any) -> "User":
        """Create a user with a normalised, lower-case email and a hashed password.

        Args:
            email: Sign-in email; stored in lower case.
            password: Plain password; stored hashed.
            role: The user's role.
            extra: Other user fields to set.

        Returns:
            The saved user.
        """
        if not email:
            raise ValueError("An email address is required.")
        user = self.model(email=self.normalize_email(email).lower(), role=role, **extra)
        user.set_password(password)  # None gives an unusable password until one is set
        user.save(using=self._db)
        return user


class User(BaseModel, AbstractBaseUser):
    """A member of the tenant's staff: owner, manager, box office and so on.

    Buyers never have accounts. Roles and permissions are added in a later step.
    """

    email = models.EmailField(unique=True)
    name = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)
    role = models.ForeignKey("access.Role", on_delete=models.PROTECT, related_name="users")
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    def __str__(self) -> str:
        """Show the user as their email.

        Returns:
            The user's email.
        """
        return self.email

    @property
    def second_step_required(self) -> bool:
        """True when the user's role demands the second sign-in step.

        Returns:
            True when the role demands it.
        """
        return bool(self.role.requires_second_step)

    def is_locked(self, now: datetime | None = None) -> bool:
        """Return True while the account is locked after too many failed sign-ins.

        Args:
            now: The current time; passed in by tests, otherwise read from the clock.

        Returns:
            True while the lock is in force.
        """
        moment = now or timezone.now()
        return self.locked_until is not None and self.locked_until > moment

    def register_failed_login(self, now: datetime | None = None) -> None:
        """Count a failed sign-in and lock the account once the limit is reached.

        Args:
            now: The current time.
        """
        moment = now or timezone.now()
        self.failed_login_count += 1
        if self.failed_login_count >= settings.AUTH_MAX_FAILED_ATTEMPTS:
            self.locked_until = moment + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES)
            self.failed_login_count = 0
        self.save(update_fields=["failed_login_count", "locked_until", "updated_at"])

    def reset_failed_logins(self) -> None:
        """Clear the failure count and any lock after a successful sign-in."""
        if self.failed_login_count or self.locked_until:
            self.failed_login_count = 0
            self.locked_until = None
            self.save(update_fields=["failed_login_count", "locked_until", "updated_at"])


class TotpDevice(BaseModel):
    """A user's authenticator app, used for the second sign-in step.

    The secret is stored encrypted. ``confirmed_at`` stays empty until the user proves they set
    the app up by entering a code. ``last_used_step`` stops a code from being used twice.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="totp_device")
    secret_encrypted = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_step = models.BigIntegerField(null=True, blank=True)

    def __str__(self) -> str:
        """Show the device with its owner.

        Returns:
            A label naming the user.
        """
        return f"Authenticator for {self.user.email}"

    @property
    def is_confirmed(self) -> bool:
        """True once the user has proven the app works.

        Returns:
            True when the setup was confirmed.
        """
        return self.confirmed_at is not None


class RecoveryCode(BaseModel):
    """A one-time code for signing in when the authenticator app is lost. Stored as a hash."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=64, db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        """Show the code with its owner.

        Returns:
            A label naming the user.
        """
        return f"Recovery code for {self.user.email}"


class Invitation(BaseModel):
    """An invitation for someone to join the staff. There is no public sign-up.

    Only a hash of the secret link is stored, so a copy of the database cannot be used to
    accept invitations.
    """

    email = models.EmailField()
    name = models.CharField(max_length=200, blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="invitations_sent"
    )
    role = models.ForeignKey("access.Role", on_delete=models.PROTECT, related_name="invitations")
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        """Show the invitation with its email.

        Returns:
            A label naming the invited email.
        """
        return f"Invitation for {self.email}"
