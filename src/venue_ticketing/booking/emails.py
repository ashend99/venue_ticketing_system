"""The confirmation email."""

from django.conf import settings
from django.core.mail import EmailMessage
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
