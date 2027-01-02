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
``BEAT_WATCHDOG_CHECK_SECONDS``. It only runs in beat: started at import when argv looks like
``celery ... beat``, and otherwise by ``common.beat_scheduler`` when beat builds its scheduler.
Never in a worker (not even one with an embedded ``-B`` beat), the API, management commands, tests
or eager mode. ``celery beat --detach`` forks after the import-time start; the child starts its own
thread. The scheduler logs whether it runs once logging is set up.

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
_thread: threading.Thread | None = None
_stop = threading.Event()
_skip_reason: str | None = None
_status_logged = False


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


def _why_not(argv: Sequence[str], *, require_program: bool, django_settings) -> str | None:
    """Why the watchdog must not run in this process, or None when it may."""
    if "worker" in [str(arg) for arg in argv[1:]]:
        return "beat runs inside a worker"
    if require_program and not is_beat_command(argv):
        return "not a celery beat command"
    if getattr(django_settings, "CELERY_TASK_ALWAYS_EAGER", False):
        return "eager mode"
    if not getattr(django_settings, "BEAT_WATCHDOG_ENABLED", False):
        return "BEAT_WATCHDOG_ENABLED is off"
    return None


def start(
    *, argv: Sequence[str] | None = None, require_program: bool = True
) -> threading.Thread | None:
    """Start the watchdog thread (once per process) where it may run.

    ``require_program`` (the import-time start) also requires argv to look like ``celery beat``,
    so nothing else that imports ``config.celery`` starts it. The scheduler's own call passes
    False: only beat builds the scheduler, so argv[0] doesn't matter there. Never in a worker.
    """
    global _watchdog, _thread, _skip_reason
    argv = sys.argv if argv is None else argv
    if require_program and not is_beat_command(argv):
        return None  # before touching Django: most processes importing config.celery end here
    from django.conf import settings as django_settings

    reason = _why_not(argv, require_program=require_program, django_settings=django_settings)
    if reason is not None:
        _skip_reason = reason
        return None
    watchdog_settings = BeatWatchdogSettings.from_django(django_settings)
    with _lock:
        if _watchdog is not None:
            return None
        _stop.clear()
        watchdog = BeatWatchdog(settings=watchdog_settings, on_stall=terminate_beat)
        thread = threading.Thread(
            target=watchdog.run, args=(_stop,), name="celery-beat-watchdog", daemon=True
        )
        thread.start()
        _watchdog, _thread, _skip_reason = watchdog, thread, None
    return thread


def start_safely(*, require_program: bool = True) -> None:
    """``start()`` that never breaks the process calling it."""
    global _skip_reason
    try:
        start(require_program=require_program)
    except Exception:
        _skip_reason = "it could not start"
        logger.exception("Celery beat watchdog could not start; beat runs without it.")


def is_running() -> bool:
    thread = _thread
    return _watchdog is not None and thread is not None and thread.is_alive()


def report_status() -> None:
    """Log once per process whether the watchdog runs (the scheduler calls this at setup, when
    logging works; the import-time start is too early for its lines to show)."""
    global _status_logged
    if _status_logged:
        return
    _status_logged = True
    watchdog = _watchdog
    if is_running() and watchdog is not None:
        logger.info(
            "Beat watchdog running: restart after %.0fs without a completed tick (first tick "
            "within %.0fs).",
            watchdog.settings.stall_seconds,
            watchdog.settings.startup_seconds,
        )
        return
    from django.conf import settings as django_settings

    if getattr(django_settings, "BEAT_WATCHDOG_ENABLED", False):
        # Inside a worker (-B) the watchdog is meant to stay off: say so without a warning.
        log = logger.info if _skip_reason == "beat runs inside a worker" else logger.warning
        log(
            "Beat watchdog enabled but not running (%s): beat will not be restarted if its "
            "loop stops.",
            _skip_reason or "its thread has stopped",
        )
    else:
        logger.info("Beat watchdog off (BEAT_WATCHDOG_ENABLED).")


def startup_time_left() -> float | None:
    """Seconds left before the startup deadline, or None (not running, or already ticking)."""
    watchdog = _watchdog
    if watchdog is None or watchdog.last_tick is not None:
        return None
    return watchdog.settings.startup_seconds - (watchdog._clock() - watchdog.started_at)


def stop() -> None:
    """Stop the watchdog (tests; beat shutting down on purpose)."""
    global _watchdog, _thread, _skip_reason, _status_logged
    _stop.set()
    _watchdog = None
    _thread = None
    _skip_reason = None
    _status_logged = False


def _after_fork_in_child() -> None:
    """``celery beat --detach`` forks after the import-time start: the child has no watchdog
    thread, so start a fresh one there (with a fresh startup deadline)."""
    global _lock, _stop, _watchdog, _thread
    was_running = _watchdog is not None
    _lock = threading.Lock()  # the parent's lock may have been held at the fork
    _stop = threading.Event()
    _watchdog = None
    _thread = None
    if was_running:
        start_safely(require_program=False)


if hasattr(os, "register_at_fork"):  # not on Windows
    os.register_at_fork(after_in_child=_after_fork_in_child)
