"""Celery beat entries for the developer API. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "developer_api.prune_refused_requests": {
        "task": "developer_api.prune_refused_requests",
        "schedule": crontab(minute=40, hour=3),
    },
}
