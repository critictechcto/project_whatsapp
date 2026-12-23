"""Celery beat entries for the billing app. Import-light: celery.schedules only.

Crontabs run in CELERY_TIMEZONE (Asia/Kolkata)."""

from celery.schedules import crontab

BEAT_SCHEDULE = {
    "billing.expire_trials": {
        "task": "billing.expire_trials",
        "schedule": crontab(minute=7),
    },
    "billing.expire_prepaid": {
        "task": "billing.expire_prepaid",
        "schedule": crontab(minute=12),
    },
    "billing.send_renewal_reminders": {
        "task": "billing.send_renewal_reminders",
        "schedule": crontab(hour=9, minute=0),
    },
    "billing.reconcile_autopay_checkouts": {
        "task": "billing.reconcile_autopay_checkouts",
        "schedule": crontab(minute="*/10"),
    },
    "billing.end_cancelled_autopay": {
        "task": "billing.end_cancelled_autopay",
        # Before expire_prepaid (minute 12), so a prepaid plan followed by an approved auto-pay
        # plan hands over first; expire_prepaid skips those anyway.
        "schedule": crontab(minute=10),
    },
    "billing.send_trial_emails": {
        "task": "billing.send_trial_emails",
        "schedule": crontab(hour=9, minute=5),
    },
}
