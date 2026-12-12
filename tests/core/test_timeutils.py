"""Unit tests for tenant time zone helpers."""

from datetime import UTC, date, datetime

import pytest

from venue_ticketing.core.timeutils import (
    is_valid_time_zone,
    tenant_day_bounds,
    tenant_today,
    to_tenant_time,
)


def test_time_zone_names_are_validated() -> None:
    assert is_valid_time_zone("Asia/Colombo")
    assert not is_valid_time_zone("Mars/Olympus")
    assert not is_valid_time_zone("")


def test_to_tenant_time_converts_from_utc() -> None:
    moment = datetime(2026, 1, 24, 14, 0, tzinfo=UTC)
    local = to_tenant_time(moment, "Asia/Colombo")  # UTC+5:30
    assert (local.hour, local.minute) == (19, 30)


def test_to_tenant_time_rejects_naive_datetimes() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        to_tenant_time(datetime(2026, 1, 24, 14, 0), "Asia/Colombo")  # noqa: DTZ001 - naive on purpose


def test_day_bounds_follow_the_tenant_zone() -> None:
    start, end = tenant_day_bounds(date(2026, 1, 24), "Asia/Colombo")
    assert start == datetime(2026, 1, 23, 18, 30, tzinfo=UTC)
    assert end == datetime(2026, 1, 24, 18, 30, tzinfo=UTC)


def test_day_bounds_handle_a_daylight_saving_day() -> None:
    # 29 March 2026: clocks go forward in Europe/London, so that day has 23 hours.
    start, end = tenant_day_bounds(date(2026, 3, 29), "Europe/London")
    assert (end - start).total_seconds() == 23 * 3600


def test_tenant_today_depends_on_the_zone() -> None:
    now = datetime(2026, 1, 24, 20, 0, tzinfo=UTC)  # already the 25th in Colombo
    assert tenant_today("Asia/Colombo", now) == date(2026, 1, 25)
    assert tenant_today("UTC", now) == date(2026, 1, 24)
