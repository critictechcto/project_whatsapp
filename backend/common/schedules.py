BEAT_SCHEDULE = {
    "common.send_heartbeat": {
        "task": "common.send_heartbeat",
        "schedule": 300.0,
        # A ping that waited in a backlog is stale: the worker drops it. DatabaseScheduler reads
        # ``expire_seconds`` and ignores Celery's own name for it, ``expires``.
        "options": {"expire_seconds": 240},
    },
}
