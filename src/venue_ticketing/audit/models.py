"""The audit log."""

from typing import Any

from django.db import models

from venue_ticketing.core.models import BaseModel


class AuditImmutableError(Exception):
    """Raised when something tries to change or delete an audit entry."""


class AuditEntry(BaseModel):
    """One recorded action. Entries are never edited or deleted.

    The database enforces this with a trigger (see the migration), so even a mistake in code
    or a manual query cannot rewrite history. The actor's email is copied in so the entry
    stays readable if the account is later switched off.
    """

    actor = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    actor_email = models.EmailField(blank=True)
    action = models.CharField(max_length=80, db_index=True)
    target_type = models.CharField(max_length=80, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=300)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["target_type", "target_id"])]

    def __str__(self) -> str:
        """Show the entry as action and summary.

        Returns:
            The action and its summary.
        """
        return f"{self.action}: {self.summary}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Allow creating an entry, never changing one.

        Args:
            args: Extra positional arguments, passed on unchanged.
            kwargs: Extra keyword arguments, passed on unchanged.
        """
        if not self._state.adding:
            raise AuditImmutableError("Audit entries cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        """Audit entries cannot be deleted.

        Args:
            args: Extra positional arguments, passed on unchanged.
            kwargs: Extra keyword arguments, passed on unchanged.

        Returns:
            Never returns; always raises.
        """
        raise AuditImmutableError("Audit entries cannot be deleted.")
