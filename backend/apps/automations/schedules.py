"""Celery beat entries for the automations app. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "automations.resume_flow_waits": {
        "task": "automations.resume_flow_waits",
        "schedule": crontab(minute="*"),
    },
    "automations.expire_flow_sessions": {
        "task": "automations.expire_flow_sessions",
        "schedule": crontab(minute="*/5"),
    },
}
