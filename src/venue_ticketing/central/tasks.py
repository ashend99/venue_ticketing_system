"""Background job for the central admin."""

from celery import shared_task

from .services import check_tenants


@shared_task(name="central.check_tenants")
def check_tenants_task() -> int:
    """Mark tenants that stopped sending heartbeats as late, then silent. Runs every minute.

    Returns:
        Number of tenants whose state changed.
    """
    return check_tenants()
