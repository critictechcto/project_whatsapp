"""Watchdog that ends a Celery worker which has stopped taking work from the broker.

Why: a prefork worker can stay alive while its main thread never consumes again, for example
when the BRPOP connection is half-open, or the main thread is blocked in a socket read (kombu
issue #2957). Celery's own timers, events and remote control all run on that main thread, so
none of them notice. This watchdog is a daemon thread in the worker's main process that does not
depend on the main thread at all.

How it decides (every ``check_seconds``):

* During ``startup_grace_seconds`` after the worker is ready it does nothing.
* It asks the broker itself, over its own short-lived Redis connection (same URL and TLS options
  as the worker, short timeouts), how many messages wait in the queues this worker consumes.
  - Broker unreachable (connection or timeout errors): never a stall (restarting can't fix a
    broker outage; a crash loop would be worse). It logs a warning now and then and starts
    counting again once the broker answers. Any other probe error (configuration, ACL, a bug) is
    logged as an error now and then and never ends the worker either.
  - No messages waiting: idle, all is well (an idle queue or beat being down look like this).
* While every pool process runs a task that is still inside its hard time limit (plus a grace),
  the pool is legitimately full and nothing is consumed (prefetch is 1 per process): not a stall.
  One long task (a 30-minute contact import) doesn't count: the other process should consume.
* Otherwise, if messages have been waiting on every check for ``stall_seconds`` and the worker
  has received no message in that time, the worker is stuck: the watchdog writes one line plus
  the stack of every thread to stderr, SIGKILLs the pool children and ends the process with
  ``os._exit(EXIT_CODE)``, so the platform starts a fresh container. A warm shutdown would never
  finish in this state, because it needs the same blocked main thread.

Progress is "the main process received a message": the ``task_received`` signal (and
``task_revoked``/``task_rejected``/``task_unknown`` for messages it dropped, such as expired
heartbeats). These signals fire in the main process; ``task_prerun`` would fire in the children.

Settings (Django, from environment variables in ``config/settings/base.py``):
``WORKER_WATCHDOG_ENABLED``, ``WORKER_WATCHDOG_STALL_SECONDS``, ``WORKER_WATCHDOG_CHECK_SECONDS``,
``WORKER_WATCHDOG_STARTUP_GRACE_SECONDS``, ``WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS``. It only runs
in a ``celery worker`` with the prefork pool, a Redis broker and eager mode off; never in beat,
the API or tests.

Nothing it writes contains the broker URL, credentials or message contents.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

#: Exit status of a worker ended by the watchdog (EX_SOFTWARE), so it stands out in the logs.
EXIT_CODE = 70

#: Hard time limit assumed for a running task that has none at all.
FALLBACK_HARD_LIMIT_SECONDS = 3600.0

# kombu's Redis transport: queue ``q`` with priority ``p`` > 0 lives in the list ``q<sep><p>``.
KOMBU_REDIS_SEP = "\x06\x16"
KOMBU_REDIS_PRIORITY_STEPS = (0, 3, 6, 9)
KOMBU_REDIS_UNACKED_KEY = "unacked"

#: Seconds after a stall is declared before the process exits no matter what (a blocked stderr
#: pipe or a held lock can't keep a stuck worker alive).
BACKSTOP_SECONDS = 15.0

STARTUP = "startup"
BROKER_UNREACHABLE = "broker_unreachable"
PROBE_FAILED = "probe_failed"
IDLE = "idle"
BUSY = "busy"
WAITING = "waiting"
STALLED = "stalled"


@dataclass(frozen=True)
class WatchdogSettings:
    stall_seconds: float = 240.0
    check_seconds: float = 30.0
    startup_grace_seconds: float = 120.0
    probe_timeout_seconds: float = 5.0
    #: Extra time a task may run past its hard time limit before it stops counting as busy
    #: (billiard needs a moment to kill it and report back).
    busy_grace_seconds: float = 60.0
    #: Minimum time between two "broker unreachable" warnings.
    broker_warning_seconds: float = 300.0

    def __post_init__(self):
        for name in ("stall_seconds", "check_seconds", "probe_timeout_seconds"):
            if getattr(self, name) <= 0:
                raise ValueError(f"Worker watchdog: {name} must be positive.")
        if self.startup_grace_seconds < 0 or self.busy_grace_seconds < 0:
            raise ValueError("Worker watchdog: grace periods can't be negative.")
        if self.stall_seconds < 2 * self.check_seconds:
            raise ValueError("Worker watchdog: stall_seconds must be at least 2 x check_seconds.")
        if self.probe_timeout_seconds >= self.check_seconds:
            raise ValueError("Worker watchdog: probe timeout must be shorter than check_seconds.")

    @classmethod
    def from_django(cls, settings) -> WatchdogSettings | None:
        """The watchdog settings, or None when ``WORKER_WATCHDOG_ENABLED`` is off."""
        if not getattr(settings, "WORKER_WATCHDOG_ENABLED", False):
            return None
        defaults = cls()
        return cls(
            stall_seconds=float(
                getattr(settings, "WORKER_WATCHDOG_STALL_SECONDS", defaults.stall_seconds)
            ),
            check_seconds=float(
                getattr(settings, "WORKER_WATCHDOG_CHECK_SECONDS", defaults.check_seconds)
            ),
            startup_grace_seconds=float(
                getattr(
                    settings,
                    "WORKER_WATCHDOG_STARTUP_GRACE_SECONDS",
                    defaults.startup_grace_seconds,
                )
            ),
            probe_timeout_seconds=float(
                getattr(
                    settings,
                    "WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS",
                    defaults.probe_timeout_seconds,
                )
            ),
        )


@dataclass(frozen=True)
class ProbeResult:
    waiting: int  # messages in the worker's queues, not yet taken by any worker
    unacked: int  # messages taken by a worker and not acknowledged yet (diagnostics only)


class BrokerUnreachable(Exception):
    """The watchdog's own probe could not get an answer from the broker."""


class ProbeFailed(Exception):
    """The probe failed for another reason than an unreachable broker (config, ACL, a bug)."""


def is_unreachable_error(exc: BaseException) -> bool:
    """Connection and timeout errors (redis-py's, or OSError incl. socket timeouts and TLS)."""
    if isinstance(exc, OSError):
        return True
    try:
        import redis
    except ImportError:  # pragma: no cover - redis is a dependency
        return False
    return isinstance(exc, (redis.ConnectionError, redis.TimeoutError))


def queue_keys(
    queue_names: Iterable[str],
    *,
    sep: str = KOMBU_REDIS_SEP,
    priority_steps: Iterable[int] = KOMBU_REDIS_PRIORITY_STEPS,
) -> list[str]:
    """Redis list keys that hold the messages of ``queue_names`` (every priority level)."""
    keys: list[str] = []
    steps = sorted({int(step) for step in priority_steps} | {0})
    for name in dict.fromkeys(queue_names):
        for step in steps:
            key = f"{name}{sep}{step}" if step else name
            if key not in keys:
                keys.append(key)
    return keys


class RedisQueueProbe:
    """Counts waiting messages over a fresh, short-lived Redis connection on every call.

    A new connection each time means a dead connection is never reused, and a probe can never
    hang for longer than its timeouts (no retries).
    """

    def __init__(
        self,
        url: str,
        *,
        keys: list[str],
        timeout: float,
        ssl_options: dict | None = None,
        unacked_key: str = KOMBU_REDIS_UNACKED_KEY,
        client_factory: Callable | None = None,
    ):
        self._url = url
        self._keys = list(keys)
        self._timeout = timeout
        self._ssl_options = dict(ssl_options or {})
        self._unacked_key = unacked_key
        self._client_factory = client_factory

    def _client(self):
        if self._client_factory is not None:
            return self._client_factory()
        import redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry

        return redis.Redis.from_url(
            self._url,
            socket_timeout=self._timeout,
            socket_connect_timeout=self._timeout,
            retry=Retry(NoBackoff(), 0),
            health_check_interval=0,
            **self._ssl_options,
        )

    def __call__(self) -> ProbeResult:
        client = None
        try:
            client = self._client()
            pipe = client.pipeline(transaction=False)
            for key in self._keys:
                pipe.llen(key)
            pipe.hlen(self._unacked_key)
            *lengths, unacked = pipe.execute()
            return ProbeResult(waiting=sum(int(n) for n in lengths), unacked=int(unacked))
        except Exception as exc:
            # Only the type: the text of a redis error can include the host or the URL.
            if is_unreachable_error(exc):
                raise BrokerUnreachable(type(exc).__name__) from None
            raise ProbeFailed(type(exc).__name__) from None
        finally:
            if client is not None:
                with contextlib.suppress(Exception):  # closing a broken connection may fail
                    client.close()


def snapshot(requests) -> list | None:
    """A list copy of a WeakSet that the main thread may change meanwhile (None if it can't)."""
    for _ in range(3):
        try:
            return list(requests)
        except RuntimeError:  # "set changed size during iteration"
            continue
    return None


def count_running_tasks(
    requests,
    *,
    now: float,
    default_hard_limit: float | None,
    grace: float,
) -> int | None:
    """How many started tasks are still inside their hard time limit (plus ``grace``).

    ``requests`` are Celery ``Request`` objects (``celery.worker.state.active_requests``):
    ``time_start`` is the wall-clock start, ``time_limits`` is ``(hard, soft)`` from the message.
    None when the set can't be read this round.
    """
    items = snapshot(requests)
    if items is None:
        return None
    running = 0
    for request in items:
        started = getattr(request, "time_start", None)
        if started is None:
            continue
        limits = getattr(request, "time_limits", None) or (None, None)
        hard = limits[0] if limits else None
        if not hard:
            hard = getattr(getattr(request, "task", None), "time_limit", None)
        if not hard:
            hard = default_hard_limit or FALLBACK_HARD_LIMIT_SECONDS
        if now < started + float(hard) + grace:
            running += 1
    return running


def pool_is_full(
    requests,
    *,
    pool_size: int,
    now: float,
    default_hard_limit: float | None,
    grace: float,
) -> bool:
    """Whether every pool process runs a task inside its time limit, so none can take more work.

    With one long task and a free process the worker should still consume, so that is not full.
    When the request set can't be read this round, the answer is True (never restart on a guess).
    """
    running = count_running_tasks(
        requests, now=now, default_hard_limit=default_hard_limit, grace=grace
    )
    return running is None or running >= max(1, pool_size)


def pool_size(pool, fallback: int) -> int:
    """Number of pool processes now (``TaskPool.num_processes``), else ``fallback``."""
    try:
        size = int(pool.num_processes)
    except Exception:
        return fallback
    return size if size > 0 else fallback


@dataclass(frozen=True)
class StallReport:
    stalled_seconds: float
    waiting: int
    unacked: int


class Watchdog:
    """The decision logic. ``check()`` is called from the watchdog thread every interval."""

    def __init__(
        self,
        *,
        settings: WatchdogSettings,
        probe: Callable[[], ProbeResult],
        is_busy: Callable[[], bool],
        on_stall: Callable[[StallReport], None],
        clock: Callable[[], float] = time.monotonic,
        log: logging.Logger = logger,
    ):
        self.settings = settings
        self._probe = probe
        self._is_busy = is_busy
        self._on_stall = on_stall
        self._clock = clock
        self._log = log
        self.started_at = clock()
        self.last_progress: float | None = None
        self.waiting_since: float | None = None
        self._last_broker_warning: float | None = None
        self._last_probe_error: float | None = None

    def note_progress(self) -> None:
        """The main process received a message (called from Celery signals, any thread)."""
        self.last_progress = self._clock()

    def check(self) -> str:
        now = self._clock()
        if now - self.started_at < self.settings.startup_grace_seconds:
            return STARTUP
        try:
            result = self._probe()
        except BrokerUnreachable as exc:
            self.waiting_since = None
            if (
                self._last_broker_warning is None
                or now - self._last_broker_warning >= self.settings.broker_warning_seconds
            ):
                self._last_broker_warning = now
                self._log.warning(
                    "Celery worker watchdog: the broker does not answer (%s). Waiting; the "
                    "worker is not restarted while the broker is down.",
                    exc,
                )
            return BROKER_UNREACHABLE
        except ProbeFailed as exc:
            self.waiting_since = None
            if (
                self._last_probe_error is None
                or now - self._last_probe_error >= self.settings.broker_warning_seconds
            ):
                self._last_probe_error = now
                self._log.error(
                    "Celery worker watchdog: the broker check failed (%s). It can't tell whether "
                    "the worker is stuck, so it does nothing until the check works again.",
                    exc,
                )
            return PROBE_FAILED
        if result.waiting <= 0:
            self.waiting_since = None
            return IDLE
        if self._is_busy():
            # Every pool process holds a task inside its limit; count again once one is done.
            self.waiting_since = None
            return BUSY
        progress = self.last_progress
        if self.waiting_since is None or (progress is not None and progress >= self.waiting_since):
            self.waiting_since = now
            return WAITING
        stalled = now - self.waiting_since
        if stalled < self.settings.stall_seconds:
            return WAITING
        self._on_stall(
            StallReport(stalled_seconds=stalled, waiting=result.waiting, unacked=result.unacked)
        )
        return STALLED

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(self.settings.check_seconds):
            try:
                if self.check() == STALLED:
                    return
            except Exception:
                self._log.exception("Celery worker watchdog check failed; trying again later.")


# --- Ending the worker ----------------------------------------------------------------------


def _write_stderr(text: str) -> None:
    """Write straight to fd 2: no logging locks (the main thread may hold one) and no proxy."""
    data = text.encode("utf-8", "replace")
    while data:
        try:
            written = os.write(2, data)
        except OSError:
            return
        data = data[written:]


def format_thread_stacks(
    frames: dict[int, object] | None = None, threads: Iterable[threading.Thread] | None = None
) -> str:
    """Stack of every thread, as file:line and source line only (no local variables)."""
    frames = sys._current_frames() if frames is None else frames
    names = {t.ident: t.name for t in (threading.enumerate() if threads is None else threads)}
    parts = []
    for ident, frame in frames.items():
        parts.append(f'Thread "{names.get(ident, "?")}" ({ident}):\n')
        parts.extend(traceback.format_stack(frame))
    return "".join(parts)


def descendant_pids(parent: int, proc_root: str = "/proc") -> set[int]:
    """Every descendant of ``parent`` read from ``/proc`` (empty where there is no /proc)."""
    children: dict[int, list[int]] = {}
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return set()
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(proc_root, entry, "stat"), encoding="ascii") as fh:
                stat = fh.read()
        except OSError:
            continue
        # "pid (comm) state ppid ...": comm may contain spaces and brackets.
        fields = stat.rsplit(")", 1)[-1].split()
        if len(fields) < 2:
            continue
        try:
            children.setdefault(int(fields[1]), []).append(int(entry))
        except ValueError:
            continue
    found: set[int] = set()
    todo = [parent]
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


def pool_pids(pool) -> set[int]:
    """Pids of a prefork ``TaskPool``'s processes (billiard keeps them in ``_pool._pool``)."""
    processes = getattr(getattr(pool, "_pool", None), "_pool", None) or ()
    pids = set()
    for process in list(processes):
        pid = getattr(process, "pid", None)
        if pid:
            pids.add(int(pid))
    return pids


def stall_line(report: StallReport, settings: WatchdogSettings) -> str:
    return (
        f"Celery worker watchdog: no message received for {report.stalled_seconds:.0f}s while "
        f"{report.waiting} message(s) wait in this worker's queues (limit "
        f"{settings.stall_seconds:.0f}s, {report.unacked} unacked) and the broker answers. "
        f"Ending the worker (exit {EXIT_CODE}) so the platform restarts it. Thread stacks follow.\n"
    )


def _start_backstop(exit_process: Callable[[int], None]) -> threading.Timer:
    timer = threading.Timer(BACKSTOP_SECONDS, exit_process, (EXIT_CODE,))
    timer.daemon = True
    timer.name = "celery-worker-watchdog-backstop"
    timer.start()
    return timer


def terminate_worker(
    report: StallReport,
    *,
    settings: WatchdogSettings,
    child_pids: Callable[[], Iterable[int]],
    write: Callable[[str], None] = _write_stderr,
    kill: Callable[[int, int], None] = os.kill,
    exit_process: Callable[[int], None] = os._exit,
    stacks: Callable[[], str] = format_thread_stacks,
    start_backstop: Callable[[Callable[[int], None]], object] | None = None,
) -> None:
    """Log one line and the thread stacks, SIGKILL the pool children, then end this process.

    A backstop timer starts first and exits the process after ``BACKSTOP_SECONDS`` even if
    writing blocks (a full stderr pipe) or anything else below hangs.
    """
    (start_backstop or _start_backstop)(exit_process)
    try:
        write(stall_line(report, settings))
        write(stacks())
    finally:
        try:
            pids = set(child_pids())
        except Exception:
            pids = set()
        pids.discard(os.getpid())
        sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
        for pid in sorted(pids):
            with contextlib.suppress(OSError):  # already gone
                kill(pid, sigkill)
        exit_process(EXIT_CODE)


# --- Wiring into the worker -----------------------------------------------------------------

_lock = threading.Lock()
_watchdog: Watchdog | None = None
_stop = threading.Event()


def _note_progress(*args, **kwargs) -> None:
    watchdog = _watchdog
    if watchdog is not None:
        watchdog.note_progress()


def _is_prefork(pool) -> bool:
    return type(pool).__module__.startswith("celery.concurrency.prefork")


def _consumed_queue_names(consumer) -> list[str]:
    task_consumer = getattr(consumer, "task_consumer", None)
    queues = getattr(task_consumer, "queues", None) or ()
    names = [q.name for q in queues if getattr(q, "name", None)]
    if names:
        return names
    consume_from = consumer.app.amqp.queues.consume_from or consumer.app.amqp.queues
    return [q.name for q in consume_from.values()]


def build_watchdog(consumer, settings: WatchdogSettings) -> Watchdog | None:
    """A Watchdog for this worker, or None (with a log line) where it must not run."""
    app = consumer.app
    conf = app.conf
    if conf.task_always_eager:
        return None
    pool = getattr(consumer, "pool", None)
    if not _is_prefork(pool):
        logger.info("Celery worker watchdog is off: it only supports the prefork pool.")
        return None
    url = conf.broker_url
    if not isinstance(url, str) or urlsplit(url).scheme not in ("redis", "rediss"):
        logger.info("Celery worker watchdog is off: it only supports a Redis broker.")
        return None

    options = conf.broker_transport_options or {}
    keys = queue_keys(
        _consumed_queue_names(consumer),
        sep=options.get("sep", KOMBU_REDIS_SEP),
        priority_steps=options.get("priority_steps", KOMBU_REDIS_PRIORITY_STEPS),
    )
    ssl_options = conf.broker_use_ssl if isinstance(conf.broker_use_ssl, dict) else {}
    probe = RedisQueueProbe(
        url,
        keys=keys,
        timeout=settings.probe_timeout_seconds,
        ssl_options=ssl_options,
        unacked_key=options.get("unacked_key", KOMBU_REDIS_UNACKED_KEY),
    )

    from celery.worker import state

    fallback_size = int(conf.worker_concurrency or os.cpu_count() or 1)

    def is_busy() -> bool:
        return pool_is_full(
            state.active_requests,
            pool_size=pool_size(pool, fallback_size),
            now=time.time(),
            default_hard_limit=conf.task_time_limit,
            grace=settings.busy_grace_seconds,
        )

    def child_pids() -> set[int]:
        return pool_pids(pool) | descendant_pids(os.getpid())

    def on_stall(report: StallReport) -> None:
        terminate_worker(report, settings=settings, child_pids=child_pids)

    return Watchdog(settings=settings, probe=probe, is_busy=is_busy, on_stall=on_stall)


def start(consumer) -> threading.Thread | None:
    """Start the watchdog thread for ``consumer`` (once per process)."""
    global _watchdog
    from django.conf import settings as django_settings

    watchdog_settings = WatchdogSettings.from_django(django_settings)
    if watchdog_settings is None:
        return None
    with _lock:
        if _watchdog is not None:
            return None
        watchdog = build_watchdog(consumer, watchdog_settings)
        if watchdog is None:
            return None
        _stop.clear()
        _watchdog = watchdog
    thread = threading.Thread(
        target=watchdog.run, args=(_stop,), name="celery-worker-watchdog", daemon=True
    )
    thread.start()
    logger.info(
        "Celery worker watchdog started: restart after %.0fs without receiving while work "
        "waits (checks every %.0fs).",
        watchdog_settings.stall_seconds,
        watchdog_settings.check_seconds,
    )
    return thread


def stop() -> None:
    """Stop the watchdog (the worker is shutting down on purpose)."""
    global _watchdog
    _stop.set()
    _watchdog = None


def _on_worker_ready(sender=None, **kwargs) -> None:
    try:
        start(sender)
    except Exception:
        logger.exception("Celery worker watchdog could not start; the worker runs without it.")


def _on_worker_shutting_down(sender=None, **kwargs) -> None:
    stop()


def connect_signals() -> None:
    """Hook the watchdog into Celery's worker signals (``config/celery.py`` calls this)."""
    from celery import signals

    signals.worker_ready.connect(_on_worker_ready, weak=False)
    signals.worker_shutting_down.connect(_on_worker_shutting_down, weak=False)
    for progress_signal in (
        signals.task_received,
        signals.task_revoked,
        signals.task_rejected,
        signals.task_unknown,
    ):
        progress_signal.connect(_note_progress, weak=False)
