from celery.schedules import crontab

BEAT_SCHEDULE = {
    "message_templates.sync_all": {
        "task": "message_templates.sync_all",
        "schedule": crontab(minute=17),  # hourly, off the top of the hour
    },
    "message_templates.sweep_unused_samples": {
        "task": "message_templates.sweep_unused_samples",
        "schedule": crontab(hour=3, minute=41),  # daily, at night (IST is the beat time zone)
    },
}
