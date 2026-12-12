"""Background jobs for payments. Each is safe to run twice."""

from celery import shared_task

from . import refunds


@shared_task(name="payments.retry_refunds")
def retry_refunds() -> int:
    """Send refunds that were saved but not sent, and retry the ones that failed.

    Returns:
        Number of refunds sent or retried.
    """
    return refunds.retry_due()
