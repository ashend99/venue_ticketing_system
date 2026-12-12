"""Report tables: the nightly summary, what was sent, and exports."""

from django.db import models

from venue_ticketing.accounts.models import User
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.core.models import BaseModel


class SummaryDay(BaseModel):
    """Marks a tenant day as summarised. A summarised day is never rewritten."""

    day = models.DateField(unique=True)
    built_at = models.DateTimeField()


class DailySummary(BaseModel):
    """One day's figures for one showing and one sales channel."""

    day = models.DateField(db_index=True)
    occurrence = models.ForeignKey(Occurrence, on_delete=models.PROTECT, related_name="+")
    channel = models.CharField(max_length=12)
    tickets_sold = models.PositiveIntegerField(default=0)
    income_minor = models.BigIntegerField(default=0)
    # A cancellation or refund is counted on the day it happens, against the same showing.
    tickets_cancelled = models.PositiveIntegerField(default=0)
    refunds_minor = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["day", "occurrence", "channel"], name="one_summary_row_per_day"
            )
        ]


class DailyReportSent(BaseModel):
    """Records that a day's email went out, so a retry never sends it twice."""

    day = models.DateField(unique=True)
    sent_at = models.DateTimeField()
    recipients = models.PositiveIntegerField(default=0)


class ExportJob(BaseModel):
    """A CSV export built in the background and offered as an expiring download."""

    QUEUED = "queued"
    READY = "ready"
    FAILED = "failed"
    STATUSES = [(QUEUED, "Queued"), (READY, "Ready"), (FAILED, "Failed")]

    kind = models.CharField(max_length=30)
    date_from = models.DateField()
    date_to = models.DateField()
    status = models.CharField(max_length=6, choices=STATUSES, default=QUEUED)
    content = models.TextField(blank=True)
    filename = models.CharField(max_length=100, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    requested_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
