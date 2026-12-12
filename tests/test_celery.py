"""Unit tests for the Celery application wiring."""

from venue_ticketing import celery_app


def test_celery_app_reads_django_settings() -> None:
    assert celery_app.main == "venue_ticketing"
    assert celery_app.conf.task_always_eager is True  # test settings run tasks inline
