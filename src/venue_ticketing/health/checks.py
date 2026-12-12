"""Checks that report whether the services this backend depends on are reachable."""

from django.core.cache import cache
from django.db import connection


def check_database() -> bool:
    """Return True when PostgreSQL answers a trivial query.

    Returns:
        True when the database answers.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return False
    return True


def check_cache() -> bool:
    """Return True when the cache (Redis in deployments) accepts a write and a read.

    Returns:
        True when the cache answers.
    """
    try:
        cache.set("health:probe", "ok", timeout=5)
        return cache.get("health:probe") == "ok"
    except Exception:
        return False
