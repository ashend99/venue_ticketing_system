"""Settings for local development.

Uses a SQLite file by default so a new machine runs without any database service.
Set ``DATABASE_URL`` to a PostgreSQL URL to develop against PostgreSQL instead.
"""

import os

# Development-only default so the server starts without a .env file.
os.environ.setdefault("DJANGO_SECRET_KEY", "dev-only-secret-key-not-for-real-use")

from .base import *  # noqa: F403

DEBUG = True
