"""Celery application. Background jobs are discovered from each installed app's ``tasks.py``."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "venue_ticketing.settings.dev")

app = Celery("venue_ticketing")
# Settings that start with CELERY_ in the Django settings configure this app.
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
