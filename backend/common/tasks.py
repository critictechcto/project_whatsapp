import logging

import httpx
from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)

HEARTBEAT_TIMEOUT = 10.0

# Tests swap in an ``httpx.MockTransport``; None = httpx's real network transport.
_transport: httpx.BaseTransport | None = None


@shared_task(name="common.send_heartbeat", soft_time_limit=30, time_limit=60)
def send_heartbeat() -> None:
    """Tell an uptime monitor that Celery beat and a worker are both alive.

    GETs ``HEARTBEAT_URL`` (off when empty). The monitor raises the alarm when pings stop, so a
    failure here is only logged. The URL is a secret: it never goes into a log or an exception.
    """
    url = settings.HEARTBEAT_URL
    if not url:
        return
    if not url.lower().startswith("https://"):
        logger.warning("HEARTBEAT_URL must start with https://. No heartbeat is sent.")
        return
    try:
        with (
            httpx.Client(
                timeout=HEARTBEAT_TIMEOUT, follow_redirects=False, transport=_transport
            ) as client,
            client.stream("GET", url) as response,  # the body is not read
        ):
            status = response.status_code
    except Exception as exc:
        # The text of an httpx error can quote the URL.
        logger.warning("The heartbeat could not be sent (%s).", type(exc).__name__)
        return
    if not 200 <= status < 300:
        logger.warning("The heartbeat was not accepted: status=%s", status)
