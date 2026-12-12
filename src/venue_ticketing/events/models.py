"""The outbox table."""

from django.db import models

from venue_ticketing.core.models import BaseModel


class OutboxEvent(BaseModel):
    """Something that happened, saved in the same transaction as the change itself.

    Writing the event with the change means we can never lose it or announce something that
    was rolled back. A background job then delivers it, at least once, so handlers must cope
    with seeing the same event twice (use ``id`` to spot repeats).
    """

    type = models.CharField(max_length=100, db_index=True)
    payload = models.JSONField(default=dict, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    # When the central admin accepted it. Separate from ``published_at`` (local handlers).
    sent_to_central_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["published_at", "created_at"])]

    def __str__(self) -> str:
        """Show the event as its type.

        Returns:
            The event type.
        """
        return self.type
