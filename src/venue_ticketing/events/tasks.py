"""Background job that delivers outbox events."""

from celery import shared_task

from . import central_link
from .services import publish_pending


@shared_task(name="events.publish_pending")
def publish_pending_events() -> int:
    """Deliver waiting events. Scheduled to run every few seconds.

    Returns:
        Number of events delivered.
    """
    return publish_pending()


@shared_task(name="events.send_to_central")
def send_to_central() -> int:
    """Send waiting events to the central admin. Scheduled every 30 seconds.

    Returns:
        Number of events sent.
    """
    return central_link.send_pending()


@shared_task(name="events.send_heartbeat")
def send_heartbeat() -> bool:
    """Tell the central admin this tenant is alive. Scheduled every minute.

    Returns:
        True when the central admin answered.
    """
    return central_link.send_heartbeat()
