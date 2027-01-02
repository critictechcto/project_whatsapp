"""Per-phone-number send rate limiting for ``inbox.dispatch_message``.

``reserve(key, token)`` books a send slot on the number's token bucket and returns a
:class:`Reservation`: ``wait`` 0 means send now; otherwise the caller runs again after ``wait``
seconds, and that run (same ``token``, the message id) gets its booked slot back instead of
booking another. Tokens may go negative down to ``MAX_RESERVATION_SECONDS`` of sending, so
every queued message waits once, for its own slot, instead of polling: a number slowed to
``r`` per second sees about ``r`` dispatch runs a second. Beyond that horizon nothing is booked
and the caller tries again after a jittered wait of a few minutes.

``slow_down(key)`` is called after Meta answered 130429 (throughput reached) for that number:
the number's rate is halved, then doubles back every ``RECOVERY_DOUBLING_SECONDS`` until it is at
the full rate again. ``capacity(key, seconds)`` says how many sends the number can take in the
next ``seconds`` (campaign batches are sized by it, so they don't queue faster than a slowed
number sends). The implementation is pluggable:

- ``settings.INBOX_SEND_LIMITER`` (dotted path to a zero-argument class) wins when set.
- Otherwise a Redis token bucket is used when the default cache is Redis (dev/prod).
- Otherwise (tests, local memory cache) every send is allowed.

The Redis limiter fails open: if Redis is unreachable, sends are allowed and a warning is logged,
because Meta enforces its own throughput limits anyway (and a 130429 then waits in the database,
``models.SendWait``). All state lives in Redis with TTLs, so it needs no cleanup.
``MemoryTokenBucketLimiter`` does the same sums in memory (tests and the load test).
"""

import functools
import logging
import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)

KEY_PREFIX = "inbox:send-bucket:"
SLOW_KEY_PREFIX = "inbox:send-slow:"
SLOT_KEY_PREFIX = "inbox:send-slot:"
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
# Slots are booked at most this far ahead (well below the broker's one-hour visibility timeout
# and the 300 s cap on retry countdowns).
MAX_RESERVATION_SECONDS = 240.0
# A booked slot this close is due: the run that comes back for it sends.
SLOT_TOLERANCE_SECONDS = 0.05
# A booked slot is kept this much longer than its wait (then it lapses if its run was lost).
SLOT_TTL_EXTRA_SECONDS = 120


@dataclass(frozen=True, slots=True)
class Reservation:
    wait: float  # seconds until the caller may send; 0: now
    reserved: bool  # False: beyond the horizon, nothing booked; try again after ``wait``


NOW = Reservation(0.0, True)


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


def burst_for(full_rate: float, full_burst: float, rate: float) -> float:
    """A slowed number's burst: the same share of the full burst, at least one."""
    return max(1.0, full_burst * rate / full_rate)


def refill(
    tokens: float | None, ts: float | None, rate: float, burst: float, now: float
) -> tuple[float, float]:
    """The bucket at ``now``: a new bucket is full; tokens refill at ``rate`` up to ``burst``
    (a debt, negative tokens, is paid back the same way)."""
    if tokens is None or ts is None:
        return burst, now
    if now > ts:
        tokens, ts = tokens + (now - ts) * rate, now
    return min(burst, tokens), ts


def book(
    tokens: float, rate: float, max_wait: float = MAX_RESERVATION_SECONDS
) -> tuple[float, Reservation]:
    """Book one slot on a refilled bucket: ``(tokens after, reservation)``. Tokens may go
    negative; the slot is ``-tokens / rate`` seconds away. Beyond ``max_wait`` nothing is booked
    and the tokens stay as they are."""
    after = tokens - 1
    wait = -after / rate if after < 0 else 0.0
    if wait > max_wait:
        return tokens, Reservation(max_wait, False)
    return after, Reservation(wait, True)


def bucket_ttl(tokens: float, rate: float, burst: float) -> int:
    """Seconds until the bucket is full again, plus a minute."""
    return math.ceil(max(0.0, burst - tokens) / rate) + 60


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

local function refilled(key, rate, burst, now)
  local state = redis.call('HMGET', key, 'tokens', 'ts')
  local tokens = tonumber(state[1])
  local ts = tonumber(state[2])
  if tokens == nil or ts == nil then
    return burst, now
  end
  if now > ts then
    tokens = tokens + (now - ts) * rate
    ts = now
  end
  return math.min(burst, tokens), ts
end
"""

# The sums of ``refill`` and ``book`` above, with the slot of ``token`` (the message id) kept
# until its run comes back. Returns {wait, reserved} as strings (Redis truncates Lua numbers).
# KEYS: bucket, slowdown, slot. ARGV: full rate, full burst, now, doubling seconds, max wait,
# has token ("1"/"0"), slot tolerance, slot TTL extra.
_RESERVE_SCRIPT = (
    _EFFECTIVE_RATE_LUA
    + """
local full = tonumber(ARGV[1])
local now = tonumber(ARGV[3])
local has_token = ARGV[6] == '1'
if has_token then
  local slot = tonumber(redis.call('GET', KEYS[3]))
  if slot ~= nil then
    local remaining = slot - now
    if remaining <= tonumber(ARGV[7]) then
      redis.call('DEL', KEYS[3])
      return {'0', '1'}
    end
    return {tostring(remaining), '1'}
  end
end
local rate = effective_rate(KEYS[2], full, now, tonumber(ARGV[4]))
local burst = math.max(1, tonumber(ARGV[2]) * rate / full)
local tokens, ts = refilled(KEYS[1], rate, burst, now)
local after = tokens - 1
local wait = 0
if after < 0 then
  wait = -after / rate
end
local reserved = '1'
if wait > tonumber(ARGV[5]) then
  wait = tonumber(ARGV[5])
  reserved = '0'
else
  tokens = after
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(ts))
redis.call('EXPIRE', KEYS[1], math.ceil(math.max(0, burst - tokens) / rate) + 60)
if reserved == '1' and wait > 0 and has_token then
  redis.call('SET', KEYS[3], tostring(now + wait), 'EX', math.ceil(wait) + tonumber(ARGV[8]))
end
return {tostring(wait), reserved}
"""
)

# The number's rate and refilled tokens now, without booking: {rate, tokens}.
# KEYS: bucket, slowdown. ARGV: full rate, full burst, now, doubling seconds.
_PEEK_SCRIPT = (
    _EFFECTIVE_RATE_LUA
    + """
local full = tonumber(ARGV[1])
local now = tonumber(ARGV[3])
local rate = effective_rate(KEYS[2], full, now, tonumber(ARGV[4]))
local burst = math.max(1, tonumber(ARGV[2]) * rate / full)
local tokens = refilled(KEYS[1], rate, burst, now)
return {tostring(rate), tostring(tokens)}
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

    def reserve(self, key: str, token: str | None = None) -> Reservation:
        return NOW

    def slow_down(self, key: str) -> float:
        return DEFAULT_RATE_PER_SECOND

    def capacity(self, key: str, seconds: float) -> float | None:
        return None


class _BucketSettings:
    def __init__(self, rate_per_second, burst, doubling_seconds, clock) -> None:
        self.rate = float(
            rate_per_second
            or getattr(settings, "INBOX_SEND_RATE_PER_SECOND", DEFAULT_RATE_PER_SECOND)
        )
        self.burst = float(burst or getattr(settings, "INBOX_SEND_BURST", self.rate))
        self.doubling = float(doubling_seconds or RECOVERY_DOUBLING_SECONDS)
        self.clock: Callable[[], float] = clock or time.time

    def acquire(self, key: str) -> float:
        return self.reserve(key).wait

    def reserve(self, key: str, token: str | None = None) -> Reservation:
        raise NotImplementedError


class MemoryTokenBucketLimiter(_BucketSettings):
    """The Redis limiter's sums in one process (tests and the load test). Not shared between
    processes, so never use it in production."""

    def __init__(
        self,
        *,
        rate_per_second: float | None = None,
        burst: float | None = None,
        doubling_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(rate_per_second, burst, doubling_seconds, clock)
        self.buckets: dict[str, tuple[float, float]] = {}
        self.slowed: dict[str, tuple[float, float]] = {}
        self.slots: dict[str, float] = {}

    def current_rate(self, key: str, now: float | None = None) -> float:
        now = self.clock() if now is None else now
        slowed_rate, slowed_at = self.slowed.get(key, (None, None))
        return effective_rate(
            self.rate, slowed_rate, slowed_at, now, doubling_seconds=self.doubling
        )

    def _refilled(self, key: str, now: float) -> tuple[float, float, float]:
        rate = self.current_rate(key, now)
        tokens, ts = self.buckets.get(key, (None, None))
        tokens, ts = refill(tokens, ts, rate, burst_for(self.rate, self.burst, rate), now)
        return rate, tokens, ts

    def reserve(self, key: str, token: str | None = None) -> Reservation:
        now = self.clock()
        if token is not None and token in self.slots:
            remaining = self.slots[token] - now
            if remaining <= SLOT_TOLERANCE_SECONDS:
                del self.slots[token]
                return NOW
            return Reservation(remaining, True)
        rate, tokens, ts = self._refilled(key, now)
        tokens, reservation = book(tokens, rate)
        self.buckets[key] = (tokens, ts)
        if reservation.reserved and reservation.wait > 0 and token is not None:
            self.slots[token] = now + reservation.wait
        return reservation

    def slow_down(self, key: str) -> float:
        now = self.clock()
        slowed_rate, slowed_at = self.slowed.get(key, (None, None))
        rate, changed = rate_after_limit(
            self.rate, slowed_rate, slowed_at, now, doubling_seconds=self.doubling
        )
        if changed:
            self.slowed[key] = (rate, now)
        return rate

    def capacity(self, key: str, seconds: float) -> float:
        rate, tokens, _ = self._refilled(key, self.clock())
        return max(0.0, tokens + rate * seconds)


class RedisTokenBucketLimiter(_BucketSettings):
    def __init__(
        self,
        url: str | None = None,
        *,
        rate_per_second: float | None = None,
        burst: float | None = None,
        doubling_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(rate_per_second, burst, doubling_seconds, clock)
        self.url = url or getattr(settings, "REDIS_URL", "")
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
                client.register_script(_RESERVE_SCRIPT),
                client.register_script(_SLOWDOWN_SCRIPT),
                client.register_script(_PEEK_SCRIPT),
            )
        return self._scripts

    # Kept for callers and tests of the booking script alone.
    def _get_script(self):
        return self._get_scripts()[0]

    def reserve(self, key: str, token: str | None = None) -> Reservation:
        try:
            script = self._get_scripts()[0]
            wait, reserved = script(
                keys=[
                    f"{KEY_PREFIX}{key}",
                    f"{SLOW_KEY_PREFIX}{key}",
                    f"{SLOT_KEY_PREFIX}{token or ''}",
                ],
                args=[
                    self.rate,
                    self.burst,
                    self.clock(),
                    self.doubling,
                    MAX_RESERVATION_SECONDS,
                    "1" if token else "0",
                    SLOT_TOLERANCE_SECONDS,
                    SLOT_TTL_EXTRA_SECONDS,
                ],
            )
            return Reservation(max(0.0, float(wait)), _flag(reserved))
        except Exception as exc:  # redis.RedisError, OSError, bad URL: fail open
            logger.warning("Send limiter unavailable, allowing send: %s", type(exc).__name__)
            return NOW

    def slow_down(self, key: str) -> float:
        """Slow ``key`` down after a 130429; returns its new rate (the full rate on errors)."""
        try:
            script = self._get_scripts()[1]
            result = script(
                keys=[f"{SLOW_KEY_PREFIX}{key}"],
                args=[
                    self.rate,
                    self.clock(),
                    self.doubling,
                    SLOWDOWN_FACTOR,
                    MIN_RATE_PER_SECOND,
                    SLOWDOWN_DEBOUNCE_SECONDS,
                ],
            )
            return float(result)
        except Exception as exc:  # fail open, as reserve does
            logger.warning("Send limiter unavailable, not slowing down: %s", type(exc).__name__)
            return self.rate

    def capacity(self, key: str, seconds: float) -> float | None:
        """Sends ``key`` can take in the next ``seconds``; None when Redis is unreachable."""
        try:
            script = self._get_scripts()[2]
            rate, tokens = script(
                keys=[f"{KEY_PREFIX}{key}", f"{SLOW_KEY_PREFIX}{key}"],
                args=[self.rate, self.burst, self.clock(), self.doubling],
            )
            return max(0.0, float(tokens) + float(rate) * seconds)
        except Exception as exc:
            logger.warning("Send limiter unavailable: %s", type(exc).__name__)
            return None


def _flag(value) -> bool:
    return (value.decode() if isinstance(value, bytes) else str(value)) == "1"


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


def reserve(key: str, token: str | None = None) -> Reservation:
    """Book a send slot for ``token`` on ``key`` (see the module docstring). A custom limiter
    with only ``acquire`` is asked the old way: a wait, nothing booked."""
    current = get_limiter()
    method = getattr(current, "reserve", None)
    if method is not None:
        return method(key, token)
    return Reservation(current.acquire(key), True)


def slow_down(key: str) -> float | None:
    """Slow ``key``'s sending down after Meta's 130429. A limiter without ``slow_down`` (a custom
    one) is left as it is; returns the new rate, or None then."""
    method = getattr(get_limiter(), "slow_down", None)
    if method is None:
        return None
    return method(key)


def capacity(key: str, seconds: float) -> float | None:
    """How many sends ``key`` can take in the next ``seconds``; None when unknown (no limit)."""
    method = getattr(get_limiter(), "capacity", None)
    if method is None:
        return None
    return method(key, seconds)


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
