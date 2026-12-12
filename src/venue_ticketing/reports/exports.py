"""CSV exports, built in the background and offered as an expiring download."""

import csv
import io
from datetime import date, timedelta
from typing import Any

from django.db import transaction

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.booking.models import Order
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import tenant_day_bounds

from . import services
from .models import ExportJob

SALES = "sales"
DESK_TAKINGS = "desk_takings"
CONTACTS = "contacts"
KINDS = (SALES, DESK_TAKINGS, CONTACTS)
# Buyers' contact details need their own permission (see the access catalogue).
KIND_ACTION = {
    SALES: "report.export",
    DESK_TAKINGS: "report.export",
    CONTACTS: "report.export_contacts",
}
EXPIRES_AFTER = timedelta(hours=24)
MAX_DAYS = 366


class ExportError(Exception):
    """An export request the rules refuse."""


def _cell(value: Any) -> Any:
    """Stop a spreadsheet from running a cell as a formula.

    Args:
        value: The cell value.

    Returns:
        The value, with a leading quote when text starts with a formula character.
    """
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _csv(header: list[str], rows: list[list[Any]]) -> str:
    """Write rows as CSV text.

    Args:
        header: Column names.
        rows: The rows.

    Returns:
        The CSV text.
    """
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    return out.getvalue()


def request_export(user: User, kind: str, date_from: date, date_to: date) -> ExportJob:
    """Queue an export. The caller has already checked the permission for the kind.

    Args:
        user: The staff user asking (recorded in the audit log).
        kind: sales, desk_takings or contacts.
        date_from: First day (tenant time).
        date_to: Last day (tenant time).

    Returns:
        The queued job.
    """
    if kind not in KINDS:
        raise ExportError("Choose a kind of export.")
    if date_to < date_from or (date_to - date_from).days > MAX_DAYS:
        raise ExportError("Choose a range of up to a year.")
    with transaction.atomic():
        job = ExportJob.objects.create(
            kind=kind, date_from=date_from, date_to=date_to, requested_by=user
        )
        record(
            user,
            "report.export_requested",
            f"Asked for the {kind} export, {date_from} to {date_to}",
            job,
        )
    return job


def build(job_id: Any) -> ExportJob:
    """Build the CSV for a queued job. Safe to run twice: a ready job is left alone.

    Args:
        job_id: Primary key of the job.

    Returns:
        The job, ready (or failed with no content).
    """
    job = ExportJob.objects.get(pk=job_id)
    if job.status != ExportJob.QUEUED:
        return job
    zone = TenantSettings.load().time_zone
    if job.kind == SALES:
        rows = services.sales(job.date_from, job.date_to, "occurrence")
        header = ["Showing", "Tickets sold", "Income", "Cancelled", "Refunds", "Net income"]
        body = [
            [
                r["label"],
                r["tickets_sold"],
                r["income_minor"],
                r["tickets_cancelled"],
                r["refunds_minor"],
                r["net_minor"],
            ]
            for r in rows
        ]
    elif job.kind == DESK_TAKINGS:
        header = ["Day", "Staff", "Method", "Payments", "Amount"]
        body = [
            [r["day"], r["staff"], r["method"], r["count"], r["amount_minor"]]
            for r in services.desk_takings(job.date_from, job.date_to)
        ]
    else:
        start = tenant_day_bounds(job.date_from, zone)[0]
        end = tenant_day_bounds(job.date_to, zone)[1]
        header = ["Order", "Email", "Name", "Showing", "Starts", "Marketing consent"]
        orders = (
            Order.objects.filter(paid_at__gte=start, paid_at__lt=end, contact__isnull=False)
            .select_related("contact", "occurrence__event")
            .order_by("paid_at")
        )
        body = [
            [
                o.reference,
                o.contact.email if o.contact else "",
                o.contact.name if o.contact else "",
                o.occurrence.event.name,
                o.occurrence.starts_at.isoformat(),
                "yes" if o.marketing_consent else "no",
            ]
            for o in orders
        ]
    job.content = _csv(header, body)
    job.filename = f"{job.kind}-{job.date_from}-{job.date_to}.csv"
    job.status = ExportJob.READY
    job.expires_at = db_now() + EXPIRES_AFTER
    job.save()
    return job


def delete_expired() -> int:
    """Remove the files of exports whose download time has passed.

    Returns:
        Number of exports removed.
    """
    removed, _ = ExportJob.objects.filter(expires_at__lt=db_now()).delete()
    return removed


def job_data(job: ExportJob) -> dict[str, Any]:
    """An export for the Reports screen.

    Args:
        job: The export.

    Returns:
        A dict with its kind, range, status and expiry.
    """
    return {
        "id": str(job.pk),
        "kind": job.kind,
        "date_from": job.date_from,
        "date_to": job.date_to,
        "status": job.status,
        "filename": job.filename,
        "expires_at": job.expires_at,
        "created_at": job.created_at,
    }
