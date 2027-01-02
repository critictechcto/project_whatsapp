"""Celery beat entries for the seller alerts app. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "seller_alerts.sweep_alerts": {
        "task": "seller_alerts.sweep_alerts",
        "schedule": crontab(minute="*/5"),
        # A sweep that waited in a backlog is dropped; the next one runs 5 minutes later.
        # DatabaseScheduler reads ``expire_seconds`` (not Celery's ``expires``).
        "options": {"expire_seconds": 240},
    },
}
