"""Watchdog that ends Celery beat when its scheduler loop has stopped ticking.

Why: beat runs every periodic task from one thread. When a call on that thread blocks (a DNS
lookup for the database or the broker can block for minutes, and no connect or socket timeout
covers it), nothing is scheduled and nothing notices: the process stays up, so App Platform never
restarts it. This watchdog is a daemon thread that never touches the database or the network. It
only compares a monotonic clock with the time the scheduler last finished a tick.

How it decides (every ``check_seconds``):

* Before the first tick it allows ``startup_seconds`` from the moment it started. It starts while
  ``config.celery`` is imported, before Django loads the schedule from the database or beat
  connects to the broker, so a start that hangs there is ended too.
* After that, if no tick has finished for ``stall_seconds``, beat is stuck: it writes one line plus
  the stack of every thread to stderr and ends the process with ``os._exit(EXIT_CODE)``, so the
  platform starts a fresh container. A clean shutdown could hang on the same blocked call.

A tick is one pass of ``Scheduler.tick()`` (``common.beat_scheduler`` reports it). The
DatabaseScheduler ticks at least every 5 s (its ``max_interval``); a slow pass (a database that
takes ``connect_timeout`` to fail, a broker publish that retries) takes seconds to about two
minutes, so the default limit of 4 minutes is well clear of normal slowness.

Settings (Django, from environment variables in ``config/settings/base.py``):
``BEAT_WATCHDOG_ENABLED``, ``BEAT_WATCHDOG_STALL_SECONDS``, ``BEAT_WATCHDOG_STARTUP_SECONDS``,
``BEAT_WATCHDOG_CHECK_SECONDS``. It only runs in a ``celery beat`` process (not in a worker with an
embedded ``-B`` beat, the API, management commands or tests) and never in eager mode.

Nothing it writes contains a host name, a URL, credentials or an error message.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from common.celery_watchdog import _write_stderr, format_thread_stacks

logger = logging.getLogger(__name__)

#: Exit status of a beat ended by this watchdog (the worker watchdog uses 70).
EXIT_CODE = 71

#: Seconds after a stall is declared before the process exits no matter what (a blocked stderr
#: pipe or a held lock can't keep a stuck beat alive).
BACKSTOP_SECONDS = 15.0

STARTUP = "startup"
OK = "ok"
STALLED = "stalled"


@dataclass(frozen=True)
class BeatWatchdogSettings:
    stall_seconds: float = 240.0
    startup_seconds: float = 300.0
    check_seconds: float = 15.0

    def __post_init__(self):
        for name in ("stall_seconds", "startup_seconds", "check_seconds"):
            if getattr(self, name) <= 0:
                raise ValueError(f"Beat watchdog: {name} must be positive.")
        if self.stall_seconds < 2 * self.check_seconds:
            raise ValueError("Beat watchdog: stall_seconds must be at least 2 x check_seconds.")

    @classmethod
    def from_django(cls, settings) -> BeatWatchdogSettings | None:
        """The watchdog settings, or None when ``BEAT_WATCHDOG_ENABLED`` is off."""
        if not getattr(settings, "BEAT_WATCHDOG_ENABLED", False):
            return None
        defaults = cls()
        return cls(
            stall_seconds=float(
                getattr(settings, "BEAT_WATCHDOG_STALL_SECONDS", defaults.stall_seconds)
            ),
            startup_seconds=float(
                getattr(settings, "BEAT_WATCHDOG_STARTUP_SECONDS", defaults.startup_seconds)
            ),
            check_seconds=float(
                getattr(settings, "BEAT_WATCHDOG_CHECK_SECONDS", defaults.check_seconds)
            ),
        )


@dataclass(frozen=True)
class StallReport:
    phase: str  # "startup" (no tick yet) or "tick" (ticks stopped)
    seconds: float
    limit: float


class BeatWatchdog:
    """The decision logic. ``check()`` runs on the watchdog thread; ``note_tick()`` on beat's."""

    def __init__(
        self,
        *,
        settings: BeatWatchdogSettings,
        on_stall: Callable[[StallReport], None],
        clock: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings
        self._on_stall = on_stall
        self._clock = clock
        self.started_at = clock()
        # One float written by beat's thread and read here: atomic under CPython, no lock.
        self.last_tick: float | None = None

    def note_tick(self) -> None:
        self.last_tick = self._clock()

    def check(self) -> str:
        now = self._clock()
        last_tick = self.last_tick
        if last_tick is None:
            waited = now - self.started_at
            if waited < self.settings.startup_seconds:
                return STARTUP
            self._on_stall(StallReport("startup", waited, self.settings.startup_seconds))
            return STALLED
        idle = now - last_tick
        if idle < self.settings.stall_seconds:
            return OK
        self._on_stall(StallReport("tick", idle, self.settings.stall_seconds))
        return STALLED

    def run(self, stop) -> None:
        while not stop.wait(self.settings.check_seconds):
            try:
                if self.check() == STALLED:
                    return
            except Exception:
                logger.exception("Celery beat watchdog check failed; trying again later.")


# --- Ending beat ----------------------------------------------------------------------------


def stall_line(report: StallReport) -> str:
    if report.phase == "startup":
        what = f"beat has not finished its first scheduler tick {report.seconds:.0f}s after start"
    else:
        what = f"beat's scheduler has not finished a tick for {report.seconds:.0f}s"
    return (
        f"Celery beat watchdog: {what} (limit {report.limit:.0f}s). Ending beat (exit "
        f"{EXIT_CODE}) so the platform restarts it. Thread stacks follow.\n"
    )


def _start_backstop(exit_process: Callable[[int], None]) -> threading.Timer:
    timer = threading.Timer(BACKSTOP_SECONDS, exit_process, (EXIT_CODE,))
    timer.daemon = True
    timer.name = "celery-beat-watchdog-backstop"
    timer.start()
    return timer


def terminate_beat(
    report: StallReport,
    *,
    write: Callable[[str], None] = _write_stderr,
    exit_process: Callable[[int], None] = os._exit,
    stacks: Callable[[], str] = format_thread_stacks,
    start_backstop: Callable[[Callable[[int], None]], object] | None = None,
) -> None:
    """Write one line and the thread stacks straight to stderr, then end this process."""
    (start_backstop or _start_backstop)(exit_process)
    try:
        write(stall_line(report))
        write(stacks())
    finally:
        exit_process(EXIT_CODE)


# --- Wiring into beat -----------------------------------------------------------------------

_lock = threading.Lock()
_watchdog: BeatWatchdog | None = None
_stop = threading.Event()


def note_tick() -> None:
    """Beat finished a scheduler tick (``common.beat_scheduler`` calls this)."""
    watchdog = _watchdog
    if watchdog is not None:
        watchdog.note_tick()


def is_beat_command(argv: Sequence[str]) -> bool:
    """Whether ``argv`` runs ``celery ... beat`` (a worker with an embedded ``-B`` beat does not).

    Ending the process is only right when beat is the whole process: in a worker it would take
    the worker down with it.
    """
    if not argv:
        return False
    program = os.path.normcase(str(argv[0]))
    base = os.path.basename(program)
    runs_celery = base.startswith("celery") or program.endswith(
        os.path.normcase(os.path.join("celery", "__main__.py"))
    )
    args = [str(arg) for arg in argv[1:]]
    return runs_celery and "beat" in args and "worker" not in args


def start(*, argv: Sequence[str] | None = None) -> threading.Thread | None:
    """Start the watchdog thread if this process is ``celery beat`` (once per process)."""
    global _watchdog
    if not is_beat_command(sys.argv if argv is None else argv):
        return None
    from django.conf import settings as django_settings

    if getattr(django_settings, "CELERY_TASK_ALWAYS_EAGER", False):
        return None
    watchdog_settings = BeatWatchdogSettings.from_django(django_settings)
    if watchdog_settings is None:
        return None
    with _lock:
        if _watchdog is not None:
            return None
        _stop.clear()
        _watchdog = BeatWatchdog(settings=watchdog_settings, on_stall=terminate_beat)
        watchdog = _watchdog
    thread = threading.Thread(
        target=watchdog.run, args=(_stop,), name="celery-beat-watchdog", daemon=True
    )
    thread.start()
    logger.info(
        "Celery beat watchdog started: restart when no scheduler tick finishes for %.0fs "
        "(%.0fs for the first one), checks every %.0fs.",
        watchdog_settings.stall_seconds,
        watchdog_settings.startup_seconds,
        watchdog_settings.check_seconds,
    )
    return thread


def start_safely() -> None:
    """``start()`` that never breaks the process importing it (``config/celery.py``)."""
    try:
        start()
    except Exception:
        logger.exception("Celery beat watchdog could not start; beat runs without it.")


def stop() -> None:
    """Stop the watchdog (tests; beat shutting down on purpose)."""
    global _watchdog
    _stop.set()
    _watchdog = None
