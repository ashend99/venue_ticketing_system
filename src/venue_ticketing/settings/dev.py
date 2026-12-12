"""Settings for local development.

Runs against the PostgreSQL named in ``DATABASE_URL`` (see ``.env.example``).
"""

import os

# Development-only default so the server starts without a .env file.
os.environ.setdefault("DJANGO_SECRET_KEY", "dev-only-secret-key-not-for-real-use")
os.environ.setdefault("TOTP_ENCRYPTION_KEY", "ZGV2LW9ubHktdG90cC1rZXktZG8tbm90LXVzZS0xMjM=")

from .base import *  # noqa: F403

DEBUG = True
