"""Background job that delivers outbox events."""

from celery import shared_task

from .services import publish_pending


@shared_task(name="events.publish_pending")
def publish_pending_events() -> int:
    """Deliver waiting events. Scheduled to run every few seconds.

    Returns:
        Number of events delivered.
    """
    return publish_pending()
