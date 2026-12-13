"""Settings for local development.

Runs against the PostgreSQL named in ``DATABASE_URL`` (see ``.env.example``).
"""

import os

# Development-only default so the server starts without a .env file.
os.environ.setdefault("DJANGO_SECRET_KEY", "dev-only-secret-key-not-for-real-use")
os.environ.setdefault("TOTP_ENCRYPTION_KEY", "ZGV2LW9ubHktdG90cC1rZXktZG8tbm90LXVzZS0xMjM=")

from .base import *  # noqa: F403

DEBUG = True
# Local development signs in with the password alone. Never set this in production.
SECOND_STEP_ENABLED = False

# Local runs need no Redis: the cache lives in memory and background tasks run inline, so emails
# and exports happen during the request. Scheduled jobs (hold expiry, summaries) do not run.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_TASK_ALWAYS_EAGER = True

# The frontend dev server (Vite) runs on its own port and forwards /api here, so the browser's
# Origin is the frontend's address.
CSRF_TRUSTED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
