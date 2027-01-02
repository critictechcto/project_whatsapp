"""django-celery-beat's DatabaseScheduler, made to ride out a database outage.

``CELERY_BEAT_SCHEDULER`` points here. Written against django-celery-beat 2.9.0 (a test fails
when the installed version changes, so this file is re-checked). What changes:

* **A database outage keeps the schedule.** The ``schedule`` property checks for changes on every
  tick and reloads every entry when the schedule changed and at least every 5 minutes. Upstream, a
  database error in the reload escapes into ``tick()`` and ends beat. Here, when the check, the
  reload or saving run times fails because the database is unavailable, the last good schedule
  stays in use (entries keep their in-memory run times and beat keeps sending), one line is
  logged, and the database is tried again after 5 s, doubling up to 60 s. Until then the scheduler
  doesn't use the database: the property returns the current schedule and the periodic saves are
  skipped (names stay in ``_dirty``). The save at shutdown still tries, and so does upstream's
  disabling of an expired or one-off entry (this project has none).
* **The first load retries for a bounded time.** With no schedule yet there is nothing to keep, so
  ``setup_schedule`` retries with the same backoff for ``BEAT_STARTUP_DB_RETRY_SECONDS``, then
  exits with ``STARTUP_EXIT_CODE`` so the platform restarts beat. The wait also keeps a database
  outage from turning into a tight restart loop. The retry time is shortened to end before the
  watchdog's startup deadline.
* **No run time is lost when saving fails.** Upstream ``sync()`` pops an entry name from
  ``_dirty`` before saving it and drops it when the save raises a database error, so its new
  ``last_run_at`` never reaches the database and the entry runs again after the next reload or a
  restart. Here the name goes back into ``_dirty``, and a reload is skipped while run times are
  unsaved (it would replace them with the older ones from the database). ``CELERY_BEAT_SYNC_EVERY
  = 1`` saves after every send, so a restart repeats at most the last send (plus, during a
  database outage, the sends whose run times couldn't be saved). This covers an unavailable
  database; a save refused for one entry only (a data or permission error) keeps that name but
  doesn't block reloads, so that one entry can run once more.
* **Each finished tick is reported** to ``common.beat_watchdog``, which ends beat when ticks stop.
  ``setup_schedule`` starts the watchdog if the import-time start didn't, and logs its status.

Log lines here name the exception type only, never its message (it can carry connection details).
Upstream still logs full messages in a few places (an entry it can't add, a failed publish).
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import close_old_connections, transaction
from django.db.utils import DatabaseError, InterfaceError, OperationalError
from django_celery_beat.schedulers import DatabaseScheduler

from common import beat_watchdog

logger = logging.getLogger(__name__)

#: Any database failure: a reload or the first load that fails with one of these is retried.
DB_ERRORS = (DatabaseError, InterfaceError)
#: The database is unavailable (as opposed to a problem with one row): stop and back off.
DB_DOWN_ERRORS = (OperationalError, InterfaceError)

#: Exit status when the schedule could not be loaded at startup (EX_TEMPFAIL).
STARTUP_EXIT_CODE = 75

DEFAULT_STARTUP_RETRY_SECONDS = 120.0
#: The startup retries end at least this long before the watchdog's startup deadline.
STARTUP_MARGIN_SECONDS = 30.0
#: Unsaved run times for longer than this are logged as an error (once per outage).
UNSAVED_ERROR_SECONDS = 600.0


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
    #: First wait before using the database again after it failed, doubled up to the maximum.
    retry_initial_seconds = 5.0
    retry_max_seconds = 60.0

    _db_failures = 0
    _db_retry_at: float | None = None
    _force_reload = False
    _last_sync_failed = False
    _unsaved_since: float | None = None
    _unsaved_error_logged = False

    # --- startup ---------------------------------------------------------------------------

    def setup_schedule(self):
        # Normally running since config.celery was imported; this covers a launcher whose argv
        # didn't look like `celery beat`. Logging is set up by now, so the status line shows.
        beat_watchdog.start_safely(require_program=False)
        beat_watchdog.report_status()
        limit = self._startup_retry_seconds()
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

    def _startup_retry_seconds(self) -> float:
        limit = float(
            getattr(settings, "BEAT_STARTUP_DB_RETRY_SECONDS", DEFAULT_STARTUP_RETRY_SECONDS)
        )
        left = beat_watchdog.startup_time_left()
        if left is not None and limit > left - STARTUP_MARGIN_SECONDS:
            fitted = max(left - STARTUP_MARGIN_SECONDS, 0.0)
            logger.warning(
                "Celery beat: BEAT_STARTUP_DB_RETRY_SECONDS (%.0fs) doesn't end before the "
                "watchdog's startup deadline (%.0fs left); retrying for %.0fs instead. Keep it "
                "below BEAT_WATCHDOG_STARTUP_SECONDS.",
                limit,
                left,
                fitted,
            )
            limit = fitted
        return limit

    # --- database outages ------------------------------------------------------------------

    def _backing_off(self) -> bool:
        return self._db_retry_at is not None and _monotonic() < self._db_retry_at

    def _db_unavailable(self, exc: BaseException, action: str) -> None:
        self._db_failures += 1
        delay = min(
            self.retry_initial_seconds * 2 ** (self._db_failures - 1), self.retry_max_seconds
        )
        self._db_retry_at = _monotonic() + delay
        logger.warning(
            "Celery beat: the database is unavailable (%s while %s, attempt %d); keeping the "
            "current %d entries and trying again in %.0fs.",
            type(exc).__name__,
            action,
            self._db_failures,
            len(self._schedule or ()),
            delay,
        )

    @property
    def schedule(self):
        if self._schedule is not None and self._db_retry_at is not None:
            if _monotonic() < self._db_retry_at:
                return self._schedule  # backing off: keep the schedule, leave the database alone
            self._force_reload = True  # the reload is the test that the database is back
        try:
            schedule = DatabaseScheduler.schedule.fget(self)
        except UnsavedRunTimes:
            return self._schedule  # sync() already backed off
        except DB_ERRORS as exc:
            if self._schedule is None:
                raise  # nothing to keep yet: setup_schedule() retries
            self._db_unavailable(exc, "reloading the schedule")
            return self._schedule
        finally:
            self._force_reload = False
        if self._db_retry_at is not None and not self._backing_off():
            logger.info(
                "Celery beat: reloaded the schedule from the database after %d failed attempt(s).",
                self._db_failures,
            )
            self._db_failures = 0
            self._db_retry_at = None
        return schedule

    def schedule_changed(self):
        """Upstream's check, except that a failure starts the backoff (upstream just logs it)."""
        if self._force_reload:
            return True  # no need to ask: a full reload follows
        try:
            close_old_connections()
            # Upstream commits so MySQL's REPEATABLE READ sees other transactions' changes.
            with contextlib.suppress(transaction.TransactionManagementError):
                transaction.commit()
            last, ts = self._last_timestamp, self.Changes.last_change()
        except DB_ERRORS as exc:
            if self._schedule is not None:
                self._db_unavailable(exc, "checking for changes")
            return False
        try:
            if ts and ts > (last or ts):
                return True
        finally:
            self._last_timestamp = ts
        return False

    def all_as_schedule(self):
        # The property calls sync() right before this. If that left run times unsaved, the rows
        # still hold the previous run times: loading them would send those entries again.
        if self._schedule is not None and self._last_sync_failed:
            raise UnsavedRunTimes()
        return super().all_as_schedule()

    # --- saving run times ------------------------------------------------------------------

    def _do_sync(self):
        # The periodic save (every send with CELERY_BEAT_SYNC_EVERY = 1, and every 3 minutes).
        # While backing off, skip it: the names stay in _dirty for the next try.
        if self._backing_off():
            self._last_sync = time.monotonic()
            self._tasks_since_sync = 0
            return
        super()._do_sync()

    def sync(self):
        """Upstream ``sync()``, except that no name whose save failed leaves ``_dirty``.

        The database being unavailable stops the loop and starts the backoff. Any other error
        belongs to one entry (like upstream's missing row): it is kept and the loop goes on.
        """
        failed: set[str] = set()
        self._last_sync_failed = False
        try:
            close_old_connections()
            while self._dirty:
                name = self._dirty.pop()
                try:
                    self._schedule[name].save()
                except DB_DOWN_ERRORS:
                    failed.add(name)
                    raise
                except (KeyError, TypeError, ObjectDoesNotExist, DatabaseError) as exc:
                    failed.add(name)  # upstream keeps a missing row for a later try too
                    if isinstance(exc, DatabaseError):
                        logger.warning(
                            "Celery beat: could not save the run time of one entry (%s); "
                            "kept for the next sync.",
                            type(exc).__name__,
                        )
        except DB_ERRORS as exc:  # unavailable, or close_old_connections() failed
            self._last_sync_failed = True
            unsaved = len(self._dirty) + len(failed)
            self._note_unsaved(unsaved)
            if self._schedule is not None:
                self._db_unavailable(exc, f"saving the run times of {unsaved} entries")
        else:
            self._unsaved_since = None
            self._unsaved_error_logged = False
        finally:
            self._dirty |= failed

    def _note_unsaved(self, unsaved: int) -> None:
        now = _monotonic()
        if self._unsaved_since is None:
            self._unsaved_since = now
        elif not self._unsaved_error_logged and now - self._unsaved_since > UNSAVED_ERROR_SECONDS:
            self._unsaved_error_logged = True
            logger.error(
                "Celery beat: the run times of %d entries have not been saved for %.0f minutes "
                "because the database is unavailable. Beat keeps sending; a restart now would "
                "send those entries once more.",
                unsaved,
                (now - self._unsaved_since) / 60,
            )

    # --- liveness --------------------------------------------------------------------------

    def tick(self, *args, **kwargs):
        interval = super().tick(*args, **kwargs)
        beat_watchdog.note_tick()
        return interval
