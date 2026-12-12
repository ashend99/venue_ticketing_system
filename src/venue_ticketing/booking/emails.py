"""The confirmation email."""

from django.conf import settings
from django.core.mail import EmailMessage, send_mail
from django.db import transaction
from django.utils import timezone

from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import to_tenant_time
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.tickets.render import order_pdf

from .models import Order


def send_confirmation(order: Order, link: str | None = None) -> None:
    """Email the tickets as a PDF, with a link to the order page.

    ``link`` is the order link; it cannot be rebuilt from the stored hash, so a resend that has
    no token mails only the PDF and the reference.
    """
    tenant = TenantSettings.load()
    starts = to_tenant_time(order.occurrence.starts_at, tenant.time_zone)
    lines = [
        f"Thank you. Your tickets for {order.occurrence.event.name} are attached.",
        f"Date and time: {starts:%d %b %Y, %H:%M}",
        f"Order reference: {order.reference}",
        f"Total: {tenant.format_amount(order.total_minor)}",
    ]
    if link:
        lines.append(f"Your order page: {link}")
    message = EmailMessage(
        subject=f"Your tickets for {order.occurrence.event.name}",
        body="\n".join(lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[order.contact.email],
    )
    message.attach(f"tickets-{order.reference}.pdf", order_pdf(order), "application/pdf")
    message.send()
    Order.objects.filter(pk=order.pk).update(confirmation_sent_at=timezone.now())


def on_order_paid(event: OutboxEvent) -> None:
    """Outbox handler: send the confirmation once the sale is safely committed."""
    order = (
        Order.objects.select_related("contact", "occurrence__event", "occurrence__room__location")
        .filter(pk=event.payload["order_id"])
        .first()
    )
    if order is not None and order.confirmation_sent_at is None:
        send_confirmation(order)


def send_missing_confirmations() -> int:
    """Find paid orders whose email never went out and send it. Returns how many were sent."""
    sent = 0
    for order in Order.objects.filter(
        status=Order.PAID, confirmation_sent_at__isnull=True
    ).select_related("contact", "occurrence__event", "occurrence__room__location"):
        with transaction.atomic():
            send_confirmation(order)
        sent += 1
    return sent


def order_link(order: Order, token: str) -> str:
    """The address that opens one order without signing in."""
    return f"{settings.PUBLIC_BASE_URL}/orders/{order.pk}?token={token}"


def notify_email_corrected(order: Order, old_email: str, token: str) -> None:
    """Send the new codes and link to the corrected address, and tell the old address."""
    send_confirmation(order, order_link(order, token))
    tenant = TenantSettings.load()
    send_mail(
        subject=f"Order {order.reference} was moved to a different email",
        message=(
            f"The tickets for order {order.reference} were moved to another email address "
            f"by {tenant.tenant_name}. The old tickets no longer work. "
            f"If this was not expected, contact {tenant.support_email or tenant.tenant_name}."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[old_email],
    )


def notify_seat_changed(order: Order) -> None:
    """Send the updated tickets after a seat change. The old ticket no longer works."""
    send_confirmation(order)
