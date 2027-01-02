"""Per-phone-number send rate limiting for ``inbox.dispatch_message``.

A limiter's ``acquire(key)`` returns 0 when a message may be sent now, otherwise the seconds to
wait before trying again. ``slow_down(key)`` is called after Meta answered 130429 (throughput
reached) for that number: the number's rate is halved, then doubles back every
``RECOVERY_DOUBLING_SECONDS`` until it is at the full rate again. The implementation is pluggable:

- ``settings.INBOX_SEND_LIMITER`` (dotted path to a zero-argument class) wins when set.
- Otherwise a Redis token bucket is used when the default cache is Redis (dev/prod).
- Otherwise (tests, local memory cache) every send is allowed.

The Redis limiter fails open: if Redis is unreachable, sends are allowed and a warning is logged,
because Meta enforces its own throughput limits anyway (and a 130429 then waits in the database,
``models.SendWait``). The slowdown lives in Redis with a TTL, per number, so it needs no cleanup.
"""

import functools
import logging
import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)

KEY_PREFIX = "inbox:send-bucket:"
SLOW_KEY_PREFIX = "inbox:send-slow:"
# Meta's default Cloud API throughput is 80 messages per second per business number.
DEFAULT_RATE_PER_SECOND = 80.0
# After a 130429 the number's rate is multiplied by this, but never below MIN_RATE_PER_SECOND.
SLOWDOWN_FACTOR = 0.5
MIN_RATE_PER_SECOND = 1.0
# The slowed rate doubles every this many seconds after the last 130429 (from 1/s back to 80/s
# in about 3 minutes; from 40/s in 30 seconds).
RECOVERY_DOUBLING_SECONDS = 30.0
# Sends already on their way when Meta starts refusing all get 130429 at once: they count as one
# hit, so one burst halves the rate once instead of dropping it to the minimum.
SLOWDOWN_DEBOUNCE_SECONDS = 2.0


def effective_rate(
    full_rate: float,
    slowed_rate: float | None,
    slowed_at: float | None,
    now: float,
    *,
    doubling_seconds: float = RECOVERY_DOUBLING_SECONDS,
) -> float:
    """The number's rate now: ``slowed_rate`` set at ``slowed_at``, doubling every
    ``doubling_seconds`` since, up to ``full_rate``. The Lua scripts below do the same sums."""
    if slowed_rate is None or slowed_at is None:
        return full_rate
    elapsed = max(0.0, now - slowed_at)
    return min(full_rate, slowed_rate * 2 ** (elapsed / doubling_seconds))


def rate_after_limit(
    full_rate: float,
    slowed_rate: float | None,
    slowed_at: float | None,
    now: float,
    *,
    doubling_seconds: float = RECOVERY_DOUBLING_SECONDS,
    factor: float = SLOWDOWN_FACTOR,
    min_rate: float = MIN_RATE_PER_SECOND,
    debounce_seconds: float = SLOWDOWN_DEBOUNCE_SECONDS,
) -> tuple[float, bool]:
    """``(new rate, whether it changed)`` after a 130429 at ``now``."""
    current = effective_rate(
        full_rate, slowed_rate, slowed_at, now, doubling_seconds=doubling_seconds
    )
    if slowed_at is not None and 0 <= now - slowed_at < debounce_seconds:
        return current, False
    return max(min(min_rate, full_rate), current * factor), True


def slowdown_ttl(full_rate: float, rate: float, doubling_seconds: float) -> int:
    """Seconds until ``rate`` has doubled back to ``full_rate``, plus a minute."""
    doublings = math.log2(full_rate / rate) if rate < full_rate else 0.0
    return math.ceil(doubling_seconds * doublings) + 60


_EFFECTIVE_RATE_LUA = """
local function effective_rate(key, full, now, doubling)
  local slow = redis.call('HMGET', key, 'rate', 'ts')
  local slow_rate = tonumber(slow[1])
  local slow_ts = tonumber(slow[2])
  if slow_rate == nil or slow_ts == nil then
    return full, nil
  end
  local elapsed = math.max(0, now - slow_ts)
  return math.min(full, slow_rate * 2 ^ (elapsed / doubling)), slow_ts
end
"""

# Tokens refill continuously at the number's rate (the full rate, or the slowed rate recovering)
# per second up to a burst of the same share of the full burst. Returns the wait in seconds as a
# string (Redis truncates Lua numbers to integers). A denied call consumes nothing.
# KEYS: bucket, slowdown. ARGV: full rate, full burst, now, doubling seconds.
_BUCKET_SCRIPT = (
    _EFFECTIVE_RATE_LUA
    + """
local full = tonumber(ARGV[1])
local full_burst = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local rate = effective_rate(KEYS[2], full, now, tonumber(ARGV[4]))
local burst = math.max(1, full_burst * rate / full)
local state = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts = tonumber(state[2])
if tokens == nil or ts == nil then
  tokens = burst
  ts = now
end
if now > ts then
  tokens = tokens + (now - ts) * rate
  ts = now
end
tokens = math.min(burst, tokens)
local wait = 0
if tokens >= 1 then
  tokens = tokens - 1
else
  wait = (1 - tokens) / rate
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(ts))
redis.call('EXPIRE', KEYS[1], math.ceil(burst / rate) + 60)
return tostring(wait)
"""
)

# Halve the number's current rate (see ``rate_after_limit``) and keep it until it has recovered.
# KEYS: slowdown. ARGV: full rate, now, doubling seconds, factor, min rate, debounce seconds.
# Returns the new rate as a string.
_SLOWDOWN_SCRIPT = (
    _EFFECTIVE_RATE_LUA
    + """
local full = tonumber(ARGV[1])
local now = tonumber(ARGV[2])
local doubling = tonumber(ARGV[3])
local current, slow_ts = effective_rate(KEYS[1], full, now, doubling)
if slow_ts ~= nil and now - slow_ts >= 0 and now - slow_ts < tonumber(ARGV[6]) then
  return tostring(current)
end
local new = math.max(math.min(tonumber(ARGV[5]), full), current * tonumber(ARGV[4]))
redis.call('HSET', KEYS[1], 'rate', tostring(new), 'ts', tostring(now))
local doublings = 0
if new < full then
  doublings = math.log(full / new) / math.log(2)
end
redis.call('EXPIRE', KEYS[1], math.ceil(doubling * doublings) + 60)
return tostring(new)
"""
)


class SendLimiter(Protocol):
    def acquire(self, key: str) -> float:
        """0 when a send for ``key`` may happen now, else seconds to wait."""
        ...


class AllowAllLimiter:
    def acquire(self, key: str) -> float:
        return 0.0

    def slow_down(self, key: str) -> float:
        return DEFAULT_RATE_PER_SECOND


class RedisTokenBucketLimiter:
    def __init__(
        self,
        url: str | None = None,
        *,
        rate_per_second: float | None = None,
        burst: float | None = None,
        doubling_seconds: float | None = None,
    ) -> None:
        self.url = url or getattr(settings, "REDIS_URL", "")
        self.rate = float(
            rate_per_second
            or getattr(settings, "INBOX_SEND_RATE_PER_SECOND", DEFAULT_RATE_PER_SECOND)
        )
        self.burst = float(burst or getattr(settings, "INBOX_SEND_BURST", self.rate))
        self.doubling = float(doubling_seconds or RECOVERY_DOUBLING_SECONDS)
        self._scripts = None

    def _get_scripts(self):
        if self._scripts is None:
            import redis

            from common.redis_tls import redis_ssl_options

            tls = redis_ssl_options(
                self.url,
                cert_reqs=getattr(settings, "REDIS_SSL_CERT_REQS", "required"),
                ca_certs=getattr(settings, "REDIS_SSL_CA_CERTS", ""),
            )
            client = redis.Redis.from_url(
                self.url, socket_timeout=1, socket_connect_timeout=1, **tls
            )
            self._scripts = (
                client.register_script(_BUCKET_SCRIPT),
                client.register_script(_SLOWDOWN_SCRIPT),
            )
        return self._scripts

    # Kept for callers and tests of the bucket script alone.
    def _get_script(self):
        return self._get_scripts()[0]

    def acquire(self, key: str) -> float:
        try:
            bucket = self._get_scripts()[0]
            result = bucket(
                keys=[f"{KEY_PREFIX}{key}", f"{SLOW_KEY_PREFIX}{key}"],
                args=[self.rate, self.burst, time.time(), self.doubling],
            )
            return max(0.0, float(result))
        except Exception as exc:  # redis.RedisError, OSError, bad URL: fail open
            logger.warning("Send limiter unavailable, allowing send: %s", type(exc).__name__)
            return 0.0

    def slow_down(self, key: str) -> float:
        """Slow ``key`` down after a 130429; returns its new rate (the full rate on errors)."""
        try:
            script = self._get_scripts()[1]
            result = script(
                keys=[f"{SLOW_KEY_PREFIX}{key}"],
                args=[
                    self.rate,
                    time.time(),
                    self.doubling,
                    SLOWDOWN_FACTOR,
                    MIN_RATE_PER_SECOND,
                    SLOWDOWN_DEBOUNCE_SECONDS,
                ],
            )
            return float(result)
        except Exception as exc:  # fail open, as acquire does
            logger.warning("Send limiter unavailable, not slowing down: %s", type(exc).__name__)
            return self.rate


_override: SendLimiter | None = None


@functools.cache
def _build(path: str | None) -> SendLimiter:
    if path:
        return import_string(path)()
    backend = str(settings.CACHES.get("default", {}).get("BACKEND", ""))
    if backend.endswith("RedisCache") and getattr(settings, "REDIS_URL", ""):
        return RedisTokenBucketLimiter()
    return AllowAllLimiter()


def get_limiter() -> SendLimiter:
    if _override is not None:
        return _override
    return _build(getattr(settings, "INBOX_SEND_LIMITER", None))


def slow_down(key: str) -> float | None:
    """Slow ``key``'s sending down after Meta's 130429. A limiter without ``slow_down`` (a custom
    one) is left as it is; returns the new rate, or None then."""
    method = getattr(get_limiter(), "slow_down", None)
    if method is None:
        return None
    return method(key)


@contextmanager
def override_limiter(limiter: SendLimiter) -> Iterator[SendLimiter]:
    """Use ``limiter`` for every ``get_limiter()`` call inside the block (tests)."""
    global _override
    previous = _override
    _override = limiter
    try:
        yield limiter
    finally:
        _override = previous
