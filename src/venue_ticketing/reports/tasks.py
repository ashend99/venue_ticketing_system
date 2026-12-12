"""Background jobs for reports. Each is safe to run twice."""

from typing import Any
from uuid import UUID

from celery import shared_task

from . import emails, exports, services


@shared_task(name="reports.build_summaries")
def build_summaries() -> dict[str, int]:
    """Summarise finished days that have no summary, and remove expired exports.

    Returns:
        Number of days summarised and exports removed.
    """
    return {"days": services.build_missing(), "exports_removed": exports.delete_expired()}


@shared_task(name="reports.send_daily_email")
def send_daily_email() -> bool:
    """Send yesterday's report if it is time and it was not sent yet.

    Returns:
        True when an email went out.
    """
    return emails.send_daily()


@shared_task(name="reports.build_export")
def build_export(job_id: str) -> dict[str, Any]:
    """Build one CSV export.

    Args:
        job_id: Primary key of the export job.

    Returns:
        The job's ID and status.
    """
    job = exports.build(UUID(job_id))
    return {"id": str(job.pk), "status": job.status}
