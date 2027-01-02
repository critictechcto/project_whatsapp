"""Celery beat entries for the inbox app. Import-light: celery.schedules only."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "inbox.fail_stuck_messages": {
        "task": "inbox.fail_stuck_messages",
        "schedule": crontab(minute="*/5"),
    },
    # Messages waiting after Meta's 130429 whose own retry countdown was lost.
    "inbox.dispatch_waiting": {
        "task": "inbox.dispatch_waiting",
        "schedule": 15.0,
        # A sweep that waited in a backlog (workers down) is dropped: the next one does its work.
        # DatabaseScheduler reads ``expire_seconds``, not Celery's ``expires``.
        "options": {"expire_seconds": 14},
    },
}
