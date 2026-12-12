"""Background jobs for booking. Each is safe to run twice."""

from celery import shared_task

from . import corrections, emails, services


@shared_task(name="booking.expire")
def expire() -> dict[str, int]:
    """Expire unpaid orders and lapsed holds. Availability never depends on this running."""
    return {
        "orders": services.expire_orders(),
        "holds": services.expire_holds(),
        "seat_changes": corrections.expire_seat_changes(),
    }


@shared_task(name="booking.send_missing_confirmations")
def send_missing_confirmations() -> int:
    """Send confirmation emails that were lost."""
    return emails.send_missing_confirmations()
