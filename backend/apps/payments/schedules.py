"""Celery beat entries for the payments app. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "payments.poll_open_links": {
        "task": "payments.poll_open_links",
        "schedule": crontab(),  # every minute
        # A run that waited in a backlog is dropped: the next one polls the same links. The
        # scheduler ignores Celery's own ``expires`` (see common/schedules.py).
        "options": {"expire_seconds": 50},
    },
}
