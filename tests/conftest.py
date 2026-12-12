"""Shared test fixtures."""

from collections.abc import Iterator

import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def _clear_cache() -> Iterator[None]:
    """Start every test with an empty cache so request throttles never leak between tests."""
    cache.clear()
    yield
    cache.clear()
