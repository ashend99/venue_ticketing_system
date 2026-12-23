"""The daily report email."""

from datetime import date, datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import tenant_today, to_tenant_time

from . import services
from .models import DailyReportSent


def recipients(tenant: TenantSettings) -> list[str]:
    """The valid addresses in the tenant's recipient list (commas, spaces or new lines).

    Args:
        tenant: The tenant settings.

    Returns:
        The addresses, without duplicates.
    """
    found: list[str] = []
    for part in tenant.daily_report_recipients.replace(",", " ").split():
        try:
            validate_email(part)
        except ValidationError:
            continue
        if part.lower() not in found:
            found.append(part.lower())
    return found


def _money(tenant: TenantSettings, minor: int) -> str:
    """Format an amount the tenant's way.

    Args:
        tenant: The tenant settings.
        minor: Amount in minor units.

    Returns:
        The formatted amount.
    """
    return tenant.format_amount(minor)


def build_message(day: date, now: datetime) -> str:
    """The text of one day's report.

    Args:
        day: The day reported on (tenant time).
        now: Current time.

    Returns:
        The email body.
    """
    tenant = TenantSettings.load()
    rows = services.sales(day, day, "occurrence")
    total = services.totals(rows)
    lines = [
        f"Report for {day:%A %d %B %Y}",
        "",
        f"Tickets sold: {total['tickets_sold']} (cancelled: {total['tickets_cancelled']})",
        f"Income: {_money(tenant, total['income_minor'])}",
        f"Refunds: {_money(tenant, total['refunds_minor'])}",
        f"Net: {_money(tenant, total['net_minor'])}",
        "",
        "Busiest showings:",
    ]
    busiest = sorted(rows, key=lambda r: r["tickets_sold"], reverse=True)[:3]
    lines += [f"  {r['label']}: {r['tickets_sold']} tickets" for r in busiest] or ["  none"]
    lines += ["", "Next showings:"]
    lines += [
        f"  {s['event']} {to_tenant_time(s['starts_at'], tenant.time_zone):%d %b %H:%M}: "
        f"{s['percent_sold']}% sold"
        for s in services.seats_filled(now)[:3]
    ] or ["  none"]
    need = services.attention()
    lines += [
        "",
        f"Needs attention: {need['refunds']} refunds, {need['approvals']} approvals waiting",
        f"Open the panel: {settings.PUBLIC_BASE_URL}/",
    ]
    return "\n".join(lines)


def send_daily(now: datetime | None = None) -> bool:
    """Send yesterday's report once, after the tenant's chosen hour. A retry never sends it twice.

    The record that the day was sent is written in the same transaction as the sending, so a
    failed send leaves no record and is tried again.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        True when an email went out.
    """
    now = now or db_now()
    tenant = TenantSettings.load()
    to = recipients(tenant)
    if not tenant.daily_report_enabled or not to:
        return False
    local = to_tenant_time(now, tenant.time_zone)
    if local.time() < tenant.daily_report_time:
        return False
    day = tenant_today(tenant.time_zone, now) - timedelta(days=1)
    services.build_missing(now)
    try:
        with transaction.atomic():
            DailyReportSent.objects.create(day=day, sent_at=now, recipients=len(to))
            send_mail(
                subject=f"{tenant.tenant_name}: report for {day:%d %b %Y}",
                message=build_message(day, now),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=to,
            )
    except IntegrityError:
        return False
    return True
