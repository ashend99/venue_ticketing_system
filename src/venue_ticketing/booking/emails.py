"""The confirmation email."""

from datetime import datetime, timedelta

from django.conf import settings
from django.core.mail import EmailMessage, send_mail
from django.utils import timezone

from venue_ticketing.catalog.models import Reservation
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import to_tenant_time
from venue_ticketing.tickets.render import order_pdf

from .models import Order, PostponementNotice
from .services import emailed_link_token


def _address(order: Order) -> str | None:
    """Where to email an order's buyer.

    Args:
        order: The order being described or acted on.

    Returns:
        The buyer's email, or None for a desk sale that took printed tickets and no email.
    """
    return order.contact.email if order.contact is not None else None


def send_confirmation(order: Order) -> None:
    """Email the tickets as a PDF, with a link to the order page.

    The link line offers cancelling only when this order can be cancelled on the site. The refund
    terms are not repeated here: the order page shows them as they stand when it is opened.

    Args:
        order: The order being described or acted on.
    """
    from .flows import site_cancel_quote  # imported here: flows imports payments, which imports us

    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    tenant = TenantSettings.load()
    starts = to_tenant_time(order.occurrence.starts_at, tenant.time_zone)
    lines = [
        f"Thank you. Your tickets for {order.occurrence.event.name} are attached.",
        f"Date and time: {starts:%d %b %Y, %H:%M}",
        f"Order reference: {order.reference}",
        f"Total: {tenant.format_amount(order.total_minor)}",
    ]
    purpose = "view your tickets"
    if site_cancel_quote(order).available:
        purpose += " or cancel your order"
    lines += ["", f"To {purpose}, please use this link:", order_link(order)]
    message = EmailMessage(
        subject=f"Your tickets for {order.occurrence.event.name}",
        body="\n".join(lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[to],
    )
    message.attach(f"tickets-{order.reference}.pdf", order_pdf(order), "application/pdf")
    message.send()
    Order.objects.filter(pk=order.pk).update(confirmation_sent_at=timezone.now())


def deliver_confirmation(order_id: str) -> None:
    """Send an order's confirmation, unless there is nothing left to send.

    Safe to call again: a confirmation that already went out is not repeated.

    Args:
        order_id: Primary key of the order, as text.
    """
    order = (
        Order.objects.select_related("contact", "occurrence__event", "occurrence__room__location")
        .filter(pk=order_id)
        .first()
    )
    if order is not None and order.status == Order.PAID and order.confirmation_sent_at is None:
        send_confirmation(order)


def unsent_confirmations(now: datetime | None = None) -> list[str]:
    """Find paid orders whose confirmation failed or never ran.

    Orders paid very recently are left alone, because their own job may still be retrying.
    Showings more than a day old are left out, so a bad address is not retried for ever.

    Args:
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        Primary keys of the orders, as text.
    """
    now = now or timezone.now()
    found = Order.objects.filter(
        status=Order.PAID,
        confirmation_sent_at__isnull=True,
        contact__isnull=False,
        paid_at__lte=now - timedelta(minutes=settings.CONFIRMATION_SWEEP_AFTER_MINUTES),
        occurrence__starts_at__gte=now - timedelta(days=1),
    ).values_list("pk", flat=True)
    return [str(pk) for pk in found]


def order_link(order: Order) -> str:
    """The address that opens one order without signing in.

    Args:
        order: The order to link to.

    Returns:
        The order-page URL with its secret.
    """
    token = emailed_link_token(order)
    return f"{settings.PUBLIC_BASE_URL}/site/orders/{order.pk}?token={token}"


def notify_email_corrected(order: Order, old_email: str | None) -> None:
    """Send the new codes and link to the corrected address, and tell the old address.

    Args:
        order: The order being described or acted on.
        old_email: The email the order had before, or None when it had none (a desk sale).
    """
    send_confirmation(order)
    if old_email is None:
        return  # an order that had no email has nobody to tell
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


def send_code(order: Order, purpose: str, code: str) -> None:
    """Email the confirmation code for a cancellation or a postponement refund.

    Args:
        order: The order being described or acted on.
        purpose: What the code is for: cancel or postponement_refund.
        code: The six-digit code to email.
    """
    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    what = "cancel your order" if purpose == "cancel" else "take your refund"
    send_mail(
        subject=f"Your code for order {order.reference}",
        message=f"Enter this code to {what}: {code}\nIt works once and runs out soon.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def notify_cancelled(order: Order) -> None:
    """Tell the buyer their tickets were cancelled. Any refund is announced separately.

    Args:
        order: The order being described or acted on.
    """
    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    send_mail(
        subject=f"Your order {order.reference} was cancelled",
        message=(
            f"The tickets of order {order.reference} for {order.occurrence.event.name} "
            "were cancelled and no longer work.\n\n"
            f"To view your order, please use this link:\n{order_link(order)}"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def notify_showing_cancelled(order: Order) -> None:
    """Tell the buyer the showing was cancelled. Refunds follow separately.

    Args:
        order: The order being described or acted on.
    """
    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    tenant = TenantSettings.load()
    send_mail(
        subject=f"{order.occurrence.event.name} was cancelled",
        message=(
            f"We are sorry: the showing in order {order.reference} was cancelled and its "
            f"tickets no longer work. Contact {tenant.support_email or tenant.tenant_name} "
            "about your refund.\n\n"
            f"To view your order, please use this link:\n{order_link(order)}"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def notify_refunded(order: Order, amount_minor: int) -> None:
    """Tell the buyer that money is on its way back.

    Args:
        order: The order being described or acted on.
        amount_minor: Amount going back, in minor units.
    """
    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    tenant = TenantSettings.load()
    send_mail(
        subject=f"Refund for order {order.reference}",
        message=(
            f"We returned {tenant.format_amount(amount_minor)} for order {order.reference}. "
            "It can take a few days to show on your statement.\n\n"
            f"To view your order, please use this link:\n{order_link(order)}"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def notify_postponed(notice: PostponementNotice) -> None:
    """Email one buyer about a postponement, or about the new date once it is set.

    Args:
        notice: The postponement notice (one order, one kind) to send.
    """
    order = notice.order
    to = _address(order)
    if to is None:  # a desk sale with no email: nothing to send
        return
    tenant = TenantSettings.load()
    plan = notice.postponement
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
            f"back until {until:%d %b %Y, %H:%M} on your order page."
        )
    else:
        lines.append("Your tickets were cancelled and refunded in full. You can book again.")
    lines.append("Your old PDF still scans but shows the old date: use the updated tickets.")
    if plan.message:
        lines.append(plan.message)
    lines += ["", "To view your order, please use this link:", order_link(order)]
    send_mail(
        subject=f"{name} was postponed",
        message="\n".join(lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def _staff_address(reservation: Reservation) -> str | None:
    """Where to tell staff about a reservation: the person who made it.

    Args:
        reservation: The reservation concerned.

    Returns:
        Their email, or None when that account no longer exists.
    """
    return reservation.created_by.email if reservation.created_by is not None else None


def notify_reservation_ending(reservation: Reservation, ends_at: datetime) -> None:
    """Warn staff, about 24 hours ahead, that a reservation is about to be released.

    Args:
        reservation: The reservation that is about to end.
        ends_at: When its seats go back on sale.
    """
    to = _staff_address(reservation)
    if to is None:
        return
    tenant = TenantSettings.load()
    ends = to_tenant_time(ends_at, tenant.time_zone)
    send_mail(
        subject=f"Reservation for {reservation.holder_name} ends soon",
        message=(
            f"The seats kept for {reservation.holder_name} for "
            f"{reservation.occurrence.event.name} will go back on sale at {ends:%d %b %Y, %H:%M}. "
            "Convert or release them before then if you need to."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def notify_reservation_ended(reservation: Reservation) -> None:
    """Tell staff that a reservation ran out and its seats went back on sale.

    Args:
        reservation: The reservation that ended.
    """
    to = _staff_address(reservation)
    if to is None:
        return
    send_mail(
        subject=f"Reservation for {reservation.holder_name} was released",
        message=(
            f"The seats kept for {reservation.holder_name} for "
            f"{reservation.occurrence.event.name} ran out and are on sale again."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )


def send_payment_link(order: Order, url: str) -> None:
    """Email the payment link of a desk or phone sale to the buyer.

    Args:
        order: The unpaid order.
        url: The provider's checkout page address.
    """
    to = _address(order)
    if to is None:  # staff hand the link over in person when there is no email
        return
    send_mail(
        subject=f"Pay for your tickets, order {order.reference}",
        message=f"Pay here to get your tickets: {url}",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[to],
    )
