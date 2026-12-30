"""Tasks for the CI worker of the watchdog job (loaded through CELERY_IMPORTS in settings.py)."""

import time

from celery import shared_task


@shared_task(name="watchdog_ci.nap", soft_time_limit=110, time_limit=120)
def nap(seconds: float) -> float:
    time.sleep(seconds)
    return seconds
