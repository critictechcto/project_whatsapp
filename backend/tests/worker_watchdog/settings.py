"""Settings for the real Celery worker of the Worker watchdog CI job (never used elsewhere).

The test settings plus a real Redis broker (``REDIS_URL``), eager mode off, the CI tasks and short
watchdog thresholds so each scenario takes seconds instead of minutes.
"""

import os

from config.settings.test import *  # noqa: F403
from config.settings.test import REDIS_URL

CELERY_BROKER_URL = REDIS_URL
CELERY_BROKER_USE_SSL = None
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TASK_EAGER_PROPAGATES = False
CELERY_IMPORTS = ["tests.worker_watchdog.tasks"]

# The half-open baseline: the broker options production ran with before this branch (only the
# visibility timeout: no socket timeouts, no keepalive). Test-only switch, never in production.
if os.environ.get("WATCHDOG_CI_BROKER_OPTIONS") == "prod-before":
    CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 3600}

WORKER_WATCHDOG_ENABLED = os.environ.get("WORKER_WATCHDOG_ENABLED", "true") == "true"
WORKER_WATCHDOG_STALL_SECONDS = float(os.environ.get("WORKER_WATCHDOG_STALL_SECONDS", "12"))
WORKER_WATCHDOG_CHECK_SECONDS = float(os.environ.get("WORKER_WATCHDOG_CHECK_SECONDS", "1"))
WORKER_WATCHDOG_STARTUP_GRACE_SECONDS = float(
    os.environ.get("WORKER_WATCHDOG_STARTUP_GRACE_SECONDS", "3")
)
WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS = float(
    os.environ.get("WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS", "0.5")
)
