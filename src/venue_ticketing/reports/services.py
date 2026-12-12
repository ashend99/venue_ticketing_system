"""Sales, seats, entry and desk figures.

Figures for today come straight from the saved orders. Past days come from a nightly summary
(``DailySummary``) so reports stay fast and the booking path never updates a counter. Days follow
the tenant's time zone, and a summarised day is never rewritten: a refund or cancellation is counted
on the day it happens, against the same showing.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Count, Sum

from venue_ticketing.approvals.models import ApprovalRequest, ApprovalStatus
from venue_ticketing.booking.models import OrderItem
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import tenant_day_bounds, tenant_today, to_tenant_time
from venue_ticketing.payments.models import Payment, Refund
from venue_ticketing.tickets.models import ScanLog, Ticket

from .models import DailySummary, SummaryDay

MONEY_FIELDS = (
    "income_minor",
    "refunds_minor",
    "net_minor",
    "income_display",
    "refunds_display",
    "net_display",
)
COUNTERS = ("tickets_sold", "income_minor", "tickets_cancelled", "refunds_minor")
SLOT_MINUTES = 15


def _blank() -> dict[str, int]:
    """An empty set of counters.

    Returns:
        A dict with every counter at zero.
    """
    return dict.fromkeys(COUNTERS, 0)


def compute_day(day: date, zone: str) -> dict[tuple[Any, str], dict[str, int]]:
    """Count one tenant day straight from the saved orders and refunds.

    Args:
        day: The calendar day in the tenant's zone.
        zone: The tenant's time zone name.

    Returns:
        Counters for each (showing ID, channel) that had any activity that day.
    """
    start, end = tenant_day_bounds(day, zone)
    rows: dict[tuple[Any, str], dict[str, int]] = defaultdict(_blank)
    sold = (
        OrderItem.objects.filter(order__paid_at__gte=start, order__paid_at__lt=end)
        .values("order__occurrence_id", "order__channel")
        .annotate(n=Count("id"), money=Sum("price_minor"))
    )
    for r in sold:
        row = rows[(r["order__occurrence_id"], r["order__channel"])]
        row["tickets_sold"] += r["n"]
        row["income_minor"] += r["money"] or 0
    cancelled = (
        OrderItem.objects.filter(cancelled_at__gte=start, cancelled_at__lt=end)
        .values("order__occurrence_id", "order__channel")
        .annotate(n=Count("id"))
    )
    for r in cancelled:
        rows[(r["order__occurrence_id"], r["order__channel"])]["tickets_cancelled"] += r["n"]
    refunded = (
        Refund.objects.filter(
            status__in=[Refund.SUCCEEDED, Refund.MANUAL], updated_at__gte=start, updated_at__lt=end
        )
        .values("order__occurrence_id", "order__channel")
        .annotate(money=Sum("amount_minor"))
    )
    for r in refunded:
        rows[(r["order__occurrence_id"], r["order__channel"])]["refunds_minor"] += r["money"] or 0
    return dict(rows)


def _first_day(zone: str) -> date | None:
    """The tenant day of the oldest paid order, where summarising starts.

    Args:
        zone: The tenant's time zone name.

    Returns:
        That day, or None when nothing was ever paid.
    """
    oldest = OrderItem.objects.filter(order__paid_at__isnull=False).order_by("order__paid_at")
    first = oldest.values_list("order__paid_at", flat=True).first()
    return to_tenant_time(first, zone).date() if first else None


def build_missing(now: datetime | None = None) -> int:
    """Summarise every finished day that has no summary yet. Safe to run twice.

    Days missed because the job did not run are filled in on the next run. A day that already has a
    summary is left exactly as it is, even if the figures would differ now.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Number of days summarised.
    """
    zone = TenantSettings.load().time_zone
    today = tenant_today(zone, now or db_now())
    last = SummaryDay.objects.order_by("-day").values_list("day", flat=True).first()
    day = last + timedelta(days=1) if last else _first_day(zone)
    built = 0
    while day is not None and day < today:
        with transaction.atomic():
            _, created = SummaryDay.objects.get_or_create(
                day=day, defaults={"built_at": now or db_now()}
            )
            if created:  # pragma: no branch - false only if another worker built it first
                DailySummary.objects.bulk_create(
                    [
                        DailySummary(day=day, occurrence_id=occ, channel=channel, **counters)
                        for (occ, channel), counters in compute_day(day, zone).items()
                    ]
                )
                built += 1
        day += timedelta(days=1)
    return built


def day_rows(day: date, zone: str) -> list[dict[str, Any]]:
    """One day's rows: from the summary when the day is summarised, otherwise counted live.

    Args:
        day: The calendar day in the tenant's zone.
        zone: The tenant's time zone name.

    Returns:
        Rows with the showing ID, channel and counters.
    """
    if SummaryDay.objects.filter(day=day).exists():
        return [
            {"day": day, "occurrence_id": r.occurrence_id, "channel": r.channel}
            | {c: getattr(r, c) for c in COUNTERS}
            for r in DailySummary.objects.filter(day=day)
        ]
    return [
        {"day": day, "occurrence_id": occ, "channel": channel} | counters
        for (occ, channel), counters in compute_day(day, zone).items()
    ]


def _days(date_from: date, date_to: date) -> list[date]:
    """Every day from one date to another, inclusive.

    Args:
        date_from: First day.
        date_to: Last day.

    Returns:
        The days in order; empty when the range is backwards.
    """
    return [date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)]


def with_net(row: dict[str, Any]) -> dict[str, Any]:
    """Add the net figures: tickets still held by buyers, and income less refunds.

    Args:
        row: A row of counters.

    Returns:
        The same row with ``tickets_net`` and ``net_minor``.
    """
    row["tickets_net"] = row["tickets_sold"] - row["tickets_cancelled"]
    row["net_minor"] = row["income_minor"] - row["refunds_minor"]
    tenant = TenantSettings.load()
    for name in ("income", "refunds", "net"):
        row[f"{name}_display"] = tenant.format_amount(row[f"{name}_minor"])
    return row


def sales(date_from: date, date_to: date, group: str = "day") -> list[dict[str, Any]]:
    """Tickets sold, income, cancellations, refunds and net, grouped.

    Args:
        date_from: First day (tenant time).
        date_to: Last day (tenant time).
        group: day, occurrence, channel or tier.

    Returns:
        One row per group, in order.
    """
    zone = TenantSettings.load().time_zone
    if group == "tier":
        return _sales_by_tier(date_from, date_to, zone)
    key_of = {
        "day": lambda r: str(r["day"]),
        "occurrence": lambda r: str(r["occurrence_id"]),
        "channel": lambda r: r["channel"],
    }[group]
    grouped: dict[str, dict[str, Any]] = {}
    for day in _days(date_from, date_to):
        for r in day_rows(day, zone):
            row = grouped.setdefault(key_of(r), {"key": key_of(r)} | _blank())
            for c in COUNTERS:
                row[c] += r[c]
    if group == "occurrence":
        names = {
            str(o.pk): o
            for o in Occurrence.objects.filter(pk__in=list(grouped)).select_related("event")
        }
        for key, row in grouped.items():
            row["label"] = f"{names[key].event.name} · {names[key].starts_at:%Y-%m-%d %H:%M}"
    else:
        for key, row in grouped.items():
            row["label"] = key
    return [with_net(r) for _, r in sorted(grouped.items())]


def _sales_by_tier(date_from: date, date_to: date, zone: str) -> list[dict[str, Any]]:
    """Sales by price tier, counted live from the orders (the summary has no tier).

    Args:
        date_from: First day (tenant time).
        date_to: Last day (tenant time).
        zone: The tenant's time zone name.

    Returns:
        One row per tier name.
    """
    start = tenant_day_bounds(date_from, zone)[0]
    end = tenant_day_bounds(date_to, zone)[1]
    rows: dict[str, dict[str, Any]] = {}
    sold = (
        OrderItem.objects.filter(order__paid_at__gte=start, order__paid_at__lt=end)
        .values("tier_name")
        .annotate(n=Count("id"), money=Sum("price_minor"))
    )
    for r in sold:
        row = rows.setdefault(
            r["tier_name"], {"key": r["tier_name"], "label": r["tier_name"]} | _blank()
        )
        row["tickets_sold"] += r["n"]
        row["income_minor"] += r["money"] or 0
    cancelled = (
        OrderItem.objects.filter(cancelled_at__gte=start, cancelled_at__lt=end)
        .values("tier_name")
        .annotate(n=Count("id"))
    )
    for r in cancelled:
        row = rows.setdefault(
            r["tier_name"], {"key": r["tier_name"], "label": r["tier_name"]} | _blank()
        )
        row["tickets_cancelled"] += r["n"]
    return [with_net(r) for _, r in sorted(rows.items())]


def totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Add up report rows.

    Args:
        rows: Rows from ``sales``.

    Returns:
        Totals of every counter plus the net figures.
    """
    total = _blank()
    for row in rows:
        for c in COUNTERS:
            total[c] += row[c]
    return with_net(total)


def seats_filled(now: datetime | None = None) -> list[dict[str, Any]]:
    """Sold, held, reserved, blocked and free seats for each showing still to come.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        One row per showing, soonest first, with the share of seats sold.
    """
    now = now or db_now()
    shows = list(
        Occurrence.objects.filter(
            status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED], ends_at__gte=now
        )
        .select_related("event", "room")
        .order_by("starts_at")[:50]
    )
    counts: dict[Any, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in (
        OccurrenceSeat.objects.filter(occurrence__in=shows)
        .values("occurrence_id", "status")
        .annotate(n=Count("id"))
    ):
        counts[r["occurrence_id"]][r["status"]] = r["n"]
    result = []
    for o in shows:
        c = counts[o.pk]
        total = sum(c.values())
        # A hold that ran out but was not yet cleaned up is free again.
        held = OccurrenceSeat.objects.filter(
            occurrence=o, status=OccurrenceSeat.HELD, held_until__gt=now
        ).count()
        sold = c[OccurrenceSeat.SOLD]
        result.append(
            {
                "occurrence_id": str(o.pk),
                "event": o.event.name,
                "room": o.room.name,
                "starts_at": o.starts_at,
                "total": total,
                "sold": sold,
                "held": held,
                "reserved": c[OccurrenceSeat.RESERVED],
                "blocked": c[OccurrenceSeat.BLOCKED],
                "free": total
                - sold
                - held
                - c[OccurrenceSeat.RESERVED]
                - c[OccurrenceSeat.BLOCKED],
                "percent_sold": round(100 * sold / total) if total else 0,
            }
        )
    return result


def desk_takings(date_from: date, date_to: date) -> list[dict[str, Any]]:
    """Each staff member's cash and card machine takings by day.

    Args:
        date_from: First day (tenant time).
        date_to: Last day (tenant time).

    Returns:
        One row per day, staff member and method.
    """
    zone = TenantSettings.load().time_zone
    start = tenant_day_bounds(date_from, zone)[0]
    end = tenant_day_bounds(date_to, zone)[1]
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    payments = Payment.objects.filter(
        method__in=[Payment.CASH, Payment.CARD_MACHINE],
        status=Payment.SUCCEEDED,
        created_at__gte=start,
        created_at__lt=end,
    ).select_related("staff")
    for p in payments:
        day = str(to_tenant_time(p.created_at, zone).date())
        who = p.staff.email if p.staff else ""
        row = grouped.setdefault(
            (day, who, p.method),
            {"day": day, "staff": who, "method": p.method, "count": 0, "amount_minor": 0},
        )
        row["count"] += 1
        row["amount_minor"] += p.amount_minor
        row["amount_display"] = TenantSettings.load().format_amount(row["amount_minor"])
    return [grouped[k] for k in sorted(grouped)]


def entry(occurrence_id: Any) -> dict[str, Any]:
    """Scanned against sold for a showing, by 15-minute slot.

    Args:
        occurrence_id: Primary key of the showing.

    Returns:
        Tickets sold, tickets admitted, and admissions per slot in tenant time.
    """
    zone = TenantSettings.load().time_zone
    sold = Ticket.objects.filter(
        occurrence_id=occurrence_id, status__in=[Ticket.VALID, Ticket.USED]
    ).count()
    slots: dict[str, int] = defaultdict(int)
    logs = ScanLog.objects.filter(occurrence_id=occurrence_id, result=ScanLog.ACCEPTED)
    for created in logs.values_list("created_at", flat=True):
        local = to_tenant_time(created, zone)
        slot = local.replace(
            minute=local.minute // SLOT_MINUTES * SLOT_MINUTES, second=0, microsecond=0
        )
        slots[slot.strftime("%Y-%m-%d %H:%M")] += 1
    return {
        "sold": sold,
        "admitted": sum(slots.values()),
        "slots": [{"slot": k, "count": v} for k, v in sorted(slots.items())],
    }


def attention() -> dict[str, int]:
    """Things that need a person: failed refunds and approvals waiting.

    Returns:
        Counts of refunds that failed or need staff, and of pending approvals.
    """
    return {
        "refunds": Refund.objects.filter(status__in=[Refund.FAILED, Refund.NEEDS_STAFF]).count(),
        "approvals": ApprovalRequest.objects.filter(status=ApprovalStatus.PENDING).count(),
    }


def overview(now: datetime | None = None) -> dict[str, Any]:
    """Today's figures (counted live), the next showings' seats, and what needs attention.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        A dict with today's totals, seats filled for upcoming showings and attention counts.
    """
    now = now or db_now()
    zone = TenantSettings.load().time_zone
    today = tenant_today(zone, now)
    rows = [
        {"day": today, "occurrence_id": o, "channel": c} | n
        for (o, c), n in compute_day(today, zone).items()
    ]
    return {
        "day": today,
        "today": totals(rows),
        "seats": seats_filled(now)[:5],
        "attention": attention(),
    }
