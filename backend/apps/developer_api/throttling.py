"""Rate limits for the public API: per key, per workspace and failed keys per IP.

Fixed one-minute windows counted in the Django cache (Redis in production). If the cache is
down, the key and workspace limits fall back to counting the workspace's logged requests of the
last minute in Postgres (an indexed count), so sending never becomes unlimited. The failed-key
limit per IP fails open (it has no rows to count; keys are 256-bit random and are still checked
in Postgres). Requests whose address is unknown share one failed-key bucket with its own limit;
like every failed-key bucket it is met only after the key lookup failed.
docs/contracts/developer-api.md, "Rate limits".
"""

import contextlib
import logging
import math
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework import exceptions

from .client_ip import client_ip as real_client_ip

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60
# ip_failures_unknown: the failed-key limit shared by every request whose address is unknown,
# higher than one address's limit because it is shared (the same as one key's minute limit).
DEFAULT_LIMITS = {"key": 60, "workspace": 120, "ip_failures": 20, "ip_failures_unknown": 60}


def limit_for(name: str) -> int:
    overrides = getattr(settings, "DEVELOPER_API_RATE_LIMITS", None) or {}
    return int(overrides.get(name, DEFAULT_LIMITS[name]))


class RateLimited(exceptions.Throttled):
    """429 ``throttled`` with ``Retry-After`` and ``details: {"limit", "retry_after"}``."""

    default_code = "throttled"

    def __init__(self, *, limit: str, wait: int) -> None:
        message = f"Too many requests. Try again in {wait} seconds."
        super().__init__(wait=wait, detail=message)
        # The error envelope reads the message from default_detail and details from a dict.
        self.default_detail = message
        self.detail = {"limit": limit, "retry_after": wait}


class CacheUnavailable(Exception):
    pass


def _window_key(scope: str, ident: str, now: float) -> tuple[str, int]:
    window = int(now // WINDOW_SECONDS)
    retry_after = max(1, math.ceil((window + 1) * WINDOW_SECONDS - now))
    return f"devapi:rl:{scope}:{ident}:{window}", retry_after


def _warn(scope: str, exc: Exception) -> None:
    logger.warning("Developer API rate limit cache unavailable (%s): %s", scope, type(exc).__name__)


def _read(scope: str, ident: str) -> tuple[int, int]:
    key, retry_after = _window_key(scope, ident, time.time())
    try:
        return int(cache.get(key) or 0), retry_after
    except Exception as exc:
        _warn(scope, exc)
        raise CacheUnavailable from exc


def _increment(scope: str, ident: str) -> tuple[int, int]:
    """This window's count after adding one, and the seconds until the window ends."""
    key, retry_after = _window_key(scope, ident, time.time())
    try:
        cache.add(key, 0, timeout=WINDOW_SECONDS + 5)
        try:
            count = cache.incr(key)
        except ValueError:  # the key expired between add and incr
            cache.set(key, 1, timeout=WINDOW_SECONDS + 5)
            count = 1
    except Exception as exc:
        _warn(scope, exc)
        raise CacheUnavailable from exc
    return count, retry_after


# --- Failed keys per IP (fails open) ------------------------------------------------------------

IP_SCOPE = "ip"
UNKNOWN_IP = "unknown"


def client_ip(request) -> str:
    """The caller's address (``client_ip.client_ip``), or ``"unknown"``."""
    return real_client_ip(request) or UNKNOWN_IP


def _ip_bucket(request) -> tuple[str, int]:
    """The failed-key bucket and its limit: one per address, one shared when unknown."""
    ip = client_ip(request)
    if ip == UNKNOWN_IP:
        return ip, limit_for("ip_failures_unknown")
    return ip, limit_for("ip_failures")


def check_ip(request) -> None:
    """Refuse a failed lookup from an IP that sent too many bad keys in this window. Called
    only after the key lookup failed, so a valid key never meets this limit."""
    ip, limit = _ip_bucket(request)
    try:
        count, retry_after = _read(IP_SCOPE, ip)
    except CacheUnavailable:
        return
    if count >= limit:
        raise RateLimited(limit=IP_SCOPE, wait=retry_after)


def record_failure(request) -> None:
    with contextlib.suppress(CacheUnavailable):
        _increment(IP_SCOPE, _ip_bucket(request)[0])


# --- Per key and per workspace (database fallback) ----------------------------------------------


def _count_logged(field: str, value, limit: int, scope: str) -> None:
    """Without the cache: the requests logged in the last minute (an indexed range count on
    ``(workspace|api_key, created_at)``), against the same limit."""
    from .models import ApiRequest

    since = timezone.now() - timedelta(seconds=WINDOW_SECONDS)
    recent = ApiRequest.objects.filter(**{field: value, "created_at__gte": since})
    # Counting at most limit rows keeps the query bounded.
    if len(recent.order_by().values_list("pk", flat=True)[:limit]) < limit:
        return
    # The oldest of the counted rows leaves the window first.
    oldest = recent.order_by("created_at").values_list("created_at", flat=True).first()
    wait = WINDOW_SECONDS
    if oldest is not None:
        wait = max(1, math.ceil((oldest - since).total_seconds()))
    raise RateLimited(limit=scope, wait=wait)


def _check(scope: str, ident: str, limit: int, field: str, value) -> None:
    try:
        count, retry_after = _increment(scope, ident)
    except CacheUnavailable:
        _count_logged(field, value, limit, scope)
        return
    if count > limit:
        raise RateLimited(limit=scope, wait=retry_after)


def check_key_and_workspace(api_key) -> None:
    _check("key", str(api_key.pk), limit_for("key"), "api_key_id", api_key.pk)
    _check(
        "workspace",
        str(api_key.workspace_id),
        limit_for("workspace"),
        "workspace_id",
        api_key.workspace_id,
    )
