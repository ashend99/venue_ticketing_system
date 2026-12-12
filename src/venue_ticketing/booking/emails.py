"""The confirmation email."""

from django.conf import settings
from django.core.mail import EmailMessage, send_mail
from django.db import transaction
from django.utils import timezone

from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import to_tenant_time
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.tickets.render import order_pdf

from .models import Order, PostponementNotice


def send_confirmation(order: Order, link: str | None = None) -> None:
    """Email the tickets as a PDF, with a link to the order page.

    ``link`` is the order link; it cannot be rebuilt from the stored hash, so a resend that has no
    token mails only the PDF and the reference.

    Args:
        order: The order being described or acted on.
        link: Order-page link included in the email.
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
    """Outbox handler: send the confirmation once the sale is safely committed.

    Args:
        event: The outbox event announcing the paid order.
    """
    order = (
        Order.objects.select_related("contact", "occurrence__event", "occurrence__room__location")
        .filter(pk=event.payload["order_id"])
        .first()
    )
    if order is not None and order.confirmation_sent_at is None:
        send_confirmation(order)


def send_missing_confirmations() -> int:
    """Find paid orders whose email never went out and send it. Returns how many were sent.

    Returns:
        Number of emails sent.
    """
    sent = 0
    for order in Order.objects.filter(
        status=Order.PAID, confirmation_sent_at__isnull=True
    ).select_related("contact", "occurrence__event", "occurrence__room__location"):
        with transaction.atomic():
            send_confirmation(order)
        sent += 1
    return sent


def order_link(order: Order, token: str) -> str:
    """The address that opens one order without signing in.

    Args:
        order: The order to link to.
        token: The order's access token.

    Returns:
        The order-page URL with the token.
    """
    return f"{settings.PUBLIC_BASE_URL}/orders/{order.pk}?token={token}"


def notify_email_corrected(order: Order, old_email: str, token: str) -> None:
    """Send the new codes and link to the corrected address, and tell the old address.

    Args:
        order: The order being described or acted on.
        old_email: The email address the order had before the correction.
        token: The new access token for the corrected order.
    """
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
    """Send the updated tickets after a seat change. The old ticket no longer works.

    Args:
        order: The order being described or acted on.
    """
    send_confirmation(order)


def _page(order: Order) -> str:
    """Build the plain order-page address.

    Args:
        order: The order being described or acted on.

    Returns:
        The order-page URL without a token.
    """
    return f"{settings.PUBLIC_BASE_URL}/orders/{order.pk}"


def send_code(order: Order, purpose: str, code: str) -> None:
    """Email the confirmation code for a cancellation or a postponement refund.

    Args:
        order: The order being described or acted on.
        purpose: What the code is for: cancel or postponement_refund.
        code: The six-digit code to email.
    """
    what = "cancel your order" if purpose == "cancel" else "take your refund"
    send_mail(
        subject=f"Your code for order {order.reference}",
        message=f"Enter this code to {what}: {code}\nIt works once and runs out soon.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )


def notify_cancelled(order: Order) -> None:
    """Tell the buyer their tickets were cancelled. Any refund is announced separately.

    Args:
        order: The order being described or acted on.
    """
    send_mail(
        subject=f"Your order {order.reference} was cancelled",
        message=(
            f"The tickets of order {order.reference} for {order.occurrence.event.name} "
            "were cancelled and no longer work."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )


def notify_showing_cancelled(order: Order) -> None:
    """Tell the buyer the showing was cancelled. Refunds follow separately.

    Args:
        order: The order being described or acted on.
    """
    tenant = TenantSettings.load()
    send_mail(
        subject=f"{order.occurrence.event.name} was cancelled",
        message=(
            f"We are sorry: the showing in order {order.reference} was cancelled and its "
            f"tickets no longer work. Contact {tenant.support_email or tenant.tenant_name} "
            "about your refund."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )


def notify_refunded(order: Order, amount_minor: int) -> None:
    """Tell the buyer that money is on its way back.

    Args:
        order: The order being described or acted on.
        amount_minor: Amount going back, in minor units.
    """
    tenant = TenantSettings.load()
    send_mail(
        subject=f"Refund for order {order.reference}",
        message=(
            f"We returned {tenant.format_amount(amount_minor)} for order {order.reference}. "
            "It can take a few days to show on your statement."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )


def notify_postponed(notice: PostponementNotice) -> None:
    """Email one buyer about a postponement, or about the new date once it is set.

    Args:
        notice: The postponement notice (one order, one kind) to send.
    """
    tenant = TenantSettings.load()
    plan = notice.postponement
    order = notice.order
    name = plan.occurrence.event.name
    lines = [f"Order {order.reference}: {name} was postponed."]
    if plan.new_starts_at:
        new = to_tenant_time(plan.new_starts_at, tenant.time_zone)
        lines.append(f"The new date and time: {new:%d %b %Y, %H:%M}.")
    else:
        lines.append("The new date is not known yet. We will email you when it is.")
    if plan.option == plan.KEEP:
        lines.append("Your tickets and seats stay valid for the new date.")
    elif plan.option == plan.KEEP_REFUND and plan.refund_until:
        until = to_tenant_time(plan.refund_until, tenant.time_zone)
        lines.append(
            f"Your tickets stay valid. If you cannot come, you can ask for {plan.refund_percent}% "
            f"back until {until:%d %b %Y, %H:%M} on your order page: {_page(order)}"
        )
    else:
        lines.append("Your tickets were cancelled and refunded in full. You can book again.")
    lines.append("Your old PDF still scans but shows the old date: use the updated tickets.")
    if plan.message:
        lines.append(plan.message)
    send_mail(
        subject=f"{name} was postponed",
        message="\n".join(lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[order.contact.email],
    )
