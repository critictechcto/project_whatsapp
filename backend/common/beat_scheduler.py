"""django-celery-beat's DatabaseScheduler, made to ride out a database outage.

``CELERY_BEAT_SCHEDULER`` points here. What changes against django-celery-beat 2.9.0:

* **A failed full reload keeps the schedule.** The ``schedule`` property reloads every entry from
  the database when the schedule changed and at least every 5 minutes. Upstream, a database error
  there escapes into ``tick()`` and ends beat. Here the last good schedule stays in use (entries
  keep their in-memory run times and beat keeps sending), one line is logged, and the reload is
  tried again after 5 s, doubling up to 60 s. While it waits, the property doesn't touch the
  database at all.
* **The first load retries for a bounded time.** With no schedule yet there is nothing to keep, so
  ``setup_schedule`` retries with the same backoff for ``BEAT_STARTUP_DB_RETRY_SECONDS``, then
  exits with ``STARTUP_EXIT_CODE`` so the platform restarts beat. The wait also keeps a database
  outage from turning into a tight restart loop.
* **No run time is lost when saving fails.** Upstream ``sync()`` pops an entry name from
  ``_dirty`` before saving it and drops it when the save raises a database error, so its new
  ``last_run_at`` never reaches the database and the entry runs again after the next reload or a
  restart. Here a name whose save failed goes back into ``_dirty``, and a reload is skipped while
  unsaved run times exist (it would replace them with the older ones from the database).
* **Each finished tick is reported** to ``common.beat_watchdog``, which ends beat when ticks stop.

Log lines name the exception type only, never its message (it can carry connection details).
"""

from __future__ import annotations

import datetime
import logging
import sys
import time

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import close_old_connections
from django.db.utils import DatabaseError, InterfaceError, OperationalError
from django_celery_beat.schedulers import DatabaseScheduler

from common import beat_watchdog

logger = logging.getLogger(__name__)

#: Database failures the scheduler rides out (OperationalError is a DatabaseError; listed anyway).
DB_ERRORS = (DatabaseError, InterfaceError, OperationalError)

#: Exit status when the schedule could not be loaded at startup (EX_TEMPFAIL).
STARTUP_EXIT_CODE = 75

DEFAULT_STARTUP_RETRY_SECONDS = 120.0


# Indirections so tests can drive time and exit without sleeping or ending the test run.
def _monotonic() -> float:
    return time.monotonic()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def exit_process(code: int) -> None:
    sys.exit(code)


class UnsavedRunTimes(Exception):
    """A reload was skipped because the last sync could not save every run time."""


class ResilientDatabaseScheduler(DatabaseScheduler):
    #: First wait before retrying a failed load, doubled after each failure up to the maximum.
    retry_initial_seconds = 5.0
    retry_max_seconds = 60.0

    _reload_failures = 0
    _reload_retry_at: float | None = None
    _last_sync_failed = False

    # --- startup ---------------------------------------------------------------------------

    def setup_schedule(self):
        # Normally already started while config.celery was imported; this covers other launchers.
        beat_watchdog.start_safely()
        limit = float(
            getattr(settings, "BEAT_STARTUP_DB_RETRY_SECONDS", DEFAULT_STARTUP_RETRY_SECONDS)
        )
        deadline = _monotonic() + limit
        delay = self.retry_initial_seconds
        attempt = 0
        while True:
            attempt += 1
            try:
                super().setup_schedule()
            except DB_ERRORS as exc:
                remaining = deadline - _monotonic()
                if remaining <= 0:
                    logger.critical(
                        "Celery beat: could not load the schedule from the database (%s) in "
                        "%d attempt(s) over %.0fs. Exiting with code %d so the platform "
                        "restarts beat.",
                        type(exc).__name__,
                        attempt,
                        limit,
                        STARTUP_EXIT_CODE,
                    )
                    exit_process(STARTUP_EXIT_CODE)
                    return
                wait = min(delay, remaining)
                logger.warning(
                    "Celery beat: could not load the schedule from the database (%s, attempt "
                    "%d); trying again in %.0fs.",
                    type(exc).__name__,
                    attempt,
                    wait,
                )
                # Start the next attempt from a clean initial read.
                self._initial_read = True
                self._schedule = None
                _sleep(wait)
                delay = min(delay * 2, self.retry_max_seconds)
            else:
                if attempt > 1:
                    logger.info(
                        "Celery beat: loaded the schedule from the database after %d attempts.",
                        attempt,
                    )
                return

    # --- reloads ---------------------------------------------------------------------------

    @property
    def schedule(self):
        if self._schedule is not None and self._reload_retry_at is not None:
            if _monotonic() < self._reload_retry_at:
                return self._schedule  # backing off: keep the schedule, leave the database alone
            # Due for another try: make upstream take its "full sync" branch.
            self._last_full_sync = datetime.datetime.min
        try:
            schedule = DatabaseScheduler.schedule.fget(self)
        except (*DB_ERRORS, UnsavedRunTimes) as exc:
            if self._schedule is None:
                raise  # nothing to keep yet: setup_schedule() retries
            self._reload_failed(exc)
            return self._schedule
        if self._reload_retry_at is not None:
            logger.info(
                "Celery beat: reloaded the schedule from the database after %d failed attempt(s).",
                self._reload_failures,
            )
            self._reload_failures = 0
            self._reload_retry_at = None
        return schedule

    def _reload_failed(self, exc: BaseException) -> None:
        self._reload_failures += 1
        delay = min(
            self.retry_initial_seconds * 2 ** (self._reload_failures - 1), self.retry_max_seconds
        )
        self._reload_retry_at = _monotonic() + delay
        reason = "run times not saved yet" if isinstance(exc, UnsavedRunTimes) else "database"
        logger.warning(
            "Celery beat: could not reload the schedule (%s: %s, attempt %d); keeping the "
            "current %d entries and trying again in %.0fs.",
            reason,
            type(exc).__name__,
            self._reload_failures,
            len(self._schedule or ()),
            delay,
        )

    def all_as_schedule(self):
        # The property calls sync() right before this. If that left run times unsaved, the rows
        # still hold the previous run times: loading them would send those entries again.
        if self._schedule is not None and self._last_sync_failed:
            raise UnsavedRunTimes()
        return super().all_as_schedule()

    # --- saving run times ------------------------------------------------------------------

    def sync(self):
        """Upstream ``sync()``, except that a name whose save failed stays in ``_dirty``."""
        failed: set[str] = set()
        self._last_sync_failed = False
        try:
            close_old_connections()
            while self._dirty:
                name = self._dirty.pop()
                try:
                    self._schedule[name].save()
                except (KeyError, TypeError, ObjectDoesNotExist):
                    failed.add(name)  # upstream keeps these for a later try too
                except DB_ERRORS:
                    failed.add(name)
                    raise
        except DB_ERRORS as exc:
            self._last_sync_failed = True
            logger.warning(
                "Celery beat: could not save run times to the database (%s); %d entr%s kept "
                "for the next sync.",
                type(exc).__name__,
                len(self._dirty) + len(failed),
                "y" if len(self._dirty) + len(failed) == 1 else "ies",
            )
        finally:
            self._dirty |= failed

    # --- liveness --------------------------------------------------------------------------

    def tick(self, *args, **kwargs):
        interval = super().tick(*args, **kwargs)
        beat_watchdog.note_tick()
        return interval
