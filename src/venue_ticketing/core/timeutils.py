"""Time zone helpers.

Times are stored in UTC. The tenant's own time zone is used for display and for deciding what a
"day" means (reports, sales dates).
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

# The regions people pick a time zone from. Old aliases (US/Pacific, Etc/GMT+5) are left out.
_ZONE_REGIONS = (
    "Africa",
    "America",
    "Antarctica",
    "Asia",
    "Atlantic",
    "Australia",
    "Europe",
    "Indian",
    "Pacific",
)


def time_zone_options() -> list[str]:
    """The time zones to offer in a drop-down, sorted, with UTC first.

    Returns:
        IANA zone names such as ``Asia/Colombo``.
    """
    names = sorted(z for z in available_timezones() if z.split("/")[0] in _ZONE_REGIONS)
    return ["UTC", *names]


def is_valid_time_zone(name: str) -> bool:
    """Return True when ``name`` is a known IANA time zone, such as ``Asia/Colombo``.

    Args:
        name: The time zone name to test.

    Returns:
        True when the name is a known zone.
    """
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def to_tenant_time(moment: datetime, zone_name: str) -> datetime:
    """Convert an aware datetime into the tenant's time zone.

    Args:
        moment: A timezone-aware datetime.
        zone_name: The tenant's time zone name.

    Returns:
        The same moment in the tenant's zone.
    """
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    return moment.astimezone(ZoneInfo(zone_name))


def tenant_day_bounds(day: date, zone_name: str) -> tuple[datetime, datetime]:
    """Return the UTC start (inclusive) and end (exclusive) of a day in the tenant's zone.

    Daylight-saving changes make some days 23 or 25 hours long, so the end is the start of the next
    local day rather than start plus 24 hours.

    Args:
        day: The calendar date.
        zone_name: The tenant's time zone name.

    Returns:
        The start and end of the day, in UTC.
    """
    zone = ZoneInfo(zone_name)
    start = datetime.combine(day, time.min, tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def tenant_today(zone_name: str, now: datetime | None = None) -> date:
    """Return today's date in the tenant's zone. ``now`` is injectable for tests.

    Args:
        zone_name: The tenant's time zone name.
        now: The moment to treat as now; defaults to the real time.

    Returns:
        Today's date.
    """
    moment = now if now is not None else datetime.now(UTC)
    return to_tenant_time(moment, zone_name).date()
