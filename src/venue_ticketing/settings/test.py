"""Settings used by the automated tests.

Defaults point at a local PostgreSQL so tests run without a ``.env`` file. The
pipeline overrides ``DATABASE_URL`` to reach its own PostgreSQL service.
"""

import os

# Set defaults before base settings read the environment.
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key-not-for-real-use")
os.environ.setdefault(
    "DATABASE_URL", "postgres://postgres:postgres@localhost:5432/venue_ticketing_test"
)
os.environ.setdefault("TOTP_ENCRYPTION_KEY", "ZGV2LW9ubHktdG90cC1rZXktZG8tbm90LXVzZS0xMjM=")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/1")

from .base import *  # noqa: F403

DEBUG = False
CENTRAL_ADMIN_ENABLED = True
PLATFORM_VERSION = "1.0.0"
# Fast password hashing keeps tests quick. Never use this outside tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
# Tasks run inline in tests, so no worker is needed.
CELERY_TASK_ALWAYS_EAGER = True
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
