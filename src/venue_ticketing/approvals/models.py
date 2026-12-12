"""Approval requests."""

from django.db import models

from venue_ticketing.core.models import BaseModel


class ApprovalStatus(models.TextChoices):
    """Where a request is in its life."""

    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"
    EXPIRED = "expired", "Expired"
    USED = "used", "Used"


class ApprovalRequest(BaseModel):
    """A staff member's request to do something their role may only do with approval.

    ``payload`` holds exactly what will be done (for example the order and the new seat), so
    the approver approves that and nothing else. Once approved, the action is carried out
    once and the request becomes ``used``.
    """

    requester = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="approval_requests"
    )
    action = models.CharField(max_length=80, db_index=True)
    summary = models.CharField(max_length=300)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING, db_index=True
    )
    # A pending request lapses at expires_at; an approved one must be used before valid_until.
    expires_at = models.DateTimeField()
    valid_until = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        """Show the request as action and status.

        Returns:
            The action and status.
        """
        return f"{self.action} ({self.status})"
