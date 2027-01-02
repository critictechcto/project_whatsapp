"""Celery beat entries for the seller alerts app. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "seller_alerts.sweep_alerts": {
        "task": "seller_alerts.sweep_alerts",
        "schedule": crontab(minute="*/5"),
    },
}
