import datetime
import importlib.metadata
import logging
import sys

import environ
import pytest
from celery import beat as celery_beat
from celery.utils.imports import symbol_by_name
from django.conf import settings as django_settings
from django.db import transaction
from django.db.utils import (
    DataError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
)
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule, PeriodicTask
from django_celery_beat.schedulers import DatabaseScheduler, ModelEntry

from common import beat_scheduler as bs
from common import beat_watchdog
from config.celery import app as celery_app

# Stands in for connection details an error message could carry; it must never be logged by us.
DETAIL = "private-connection-detail"


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Changes:
    """Stands in for PeriodicTasks: ``last_change()`` answers None (no change) or raises."""

    def __init__(self, calls=None):
        self.fail = None
        self.calls = calls if calls is not None else []

    def last_change(self):
        self.calls.append("changed")
        if self.fail is not None:
            raise self.fail
        return None


class SaveEntry:
    """A schedule entry whose save() fails while ``fail`` is set."""

    def __init__(self, fail=None):
        self.fail = fail
        self.saves = 0

    def save(self):
        if self.fail is not None:
            raise self.fail
        self.saves += 1


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(bs, "_monotonic", clock)
    return clock


@pytest.fixture
def calls(monkeypatch):
    """Database calls the scheduler makes outside the patched loaders, in order."""
    calls = []
    # Inside a test's transaction the real one would close the test connection.
    monkeypatch.setattr(bs, "close_old_connections", lambda: calls.append("connections"))
    monkeypatch.setattr(transaction, "commit", lambda *args, **kwargs: None)
    return calls


@pytest.fixture
def scheduler(calls):
    sched = bs.ResilientDatabaseScheduler(app=celery_app, lazy=True)
    sched.Changes = Changes(calls)
    sched.producer = None  # cached; send_task is patched where a test sends
    yield sched
    sched._finalize.cancel()  # don't run sync() when the object is collected


@pytest.fixture
def no_watchdog():
    beat_watchdog.stop()
    yield
    thread = beat_watchdog._thread
    beat_watchdog.stop()
    if thread is not None:
        thread.join(timeout=5)


def loaded(sched, schedule, *, full_sync_due=True):
    """Put ``sched`` in the state after a successful first load."""
    sched._schedule = schedule
    sched._initial_read = False
    minutes = 6 if full_sync_due else 0
    sched._last_full_sync = datetime.datetime.now() - datetime.timedelta(minutes=minutes)
    sched._heap = ["old heap"]
    return sched


def down(exc_class=OperationalError):
    def _raise(*args, **kwargs):
        raise exc_class(DETAIL)

    return _raise


def our_records(caplog, level=logging.DEBUG):
    return [r for r in caplog.records if r.name == "common.beat_scheduler" and r.levelno >= level]


# --- wiring ---------------------------------------------------------------------------------


def test_written_for_celery_5_7():
    version = importlib.metadata.version("celery")
    assert version.startswith("5.7.") and hasattr(celery_beat.Scheduler, "_do_sync"), (
        f"celery is {version}: re-check the _do_sync and tick overrides in "
        "common/beat_scheduler.py against celery.beat.Scheduler before changing this test."
    )


def test_written_for_django_celery_beat_2_9():
    version = importlib.metadata.version("django-celery-beat")
    assert version.startswith("2.9."), (
        f"django-celery-beat is {version}: re-check common/beat_scheduler.py against its "
        "DatabaseScheduler (schedule, schedule_changed, sync, all_as_schedule, setup_schedule) "
        "before changing this test."
    )


def test_celery_uses_the_resilient_scheduler(scheduler):
    assert symbol_by_name(django_settings.CELERY_BEAT_SCHEDULER) is bs.ResilientDatabaseScheduler
    assert celery_app.conf.beat_scheduler == django_settings.CELERY_BEAT_SCHEDULER
    assert issubclass(bs.ResilientDatabaseScheduler, DatabaseScheduler)


def test_run_times_are_saved_after_every_send(scheduler):
    assert django_settings.CELERY_BEAT_SYNC_EVERY == 1
    assert scheduler.sync_every_tasks == 1


def test_connect_timeout_is_set_for_every_process():
    timeout = django_settings.DATABASES["default"]["OPTIONS"]["connect_timeout"]
    assert isinstance(timeout, int)
    assert 2 <= timeout <= 30


def test_connect_timeout_in_the_database_url_is_read_as_an_option():
    # base.py only sets a default (setdefault), so a value from the URL query wins.
    config = environ.Env.db_url_config("postgres://u:p@localhost:5432/d?connect_timeout=3")
    assert config["OPTIONS"] == {"connect_timeout": 3}


# --- database outages -----------------------------------------------------------------------


def test_reload_failure_keeps_the_schedule_and_recovers(scheduler, clock, monkeypatch, caplog):
    kept = {"a": SaveEntry()}
    loaded(scheduler, kept)
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down())
    with caplog.at_level(logging.WARNING, logger="common.beat_scheduler"):
        assert scheduler.schedule is kept
    assert scheduler._db_retry_at == clock.now + 5
    assert scheduler._heap == ["old heap"]  # beat keeps ticking from its current heap
    records = our_records(caplog)
    assert len(records) == 1
    assert "OperationalError while reloading the schedule" in records[0].getMessage()
    assert DETAIL not in caplog.text

    fresh = {"a": SaveEntry(), "b": SaveEntry()}
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", lambda self: fresh)
    clock.advance(5)
    assert scheduler.schedule is fresh
    assert scheduler._db_retry_at is None
    assert scheduler._db_failures == 0
    assert scheduler._heap == []  # rebuilt from the fresh schedule on the next tick
    assert scheduler._heap_invalidated is True


def test_no_database_use_while_backing_off(scheduler, clock, calls, monkeypatch):
    kept = {"a": SaveEntry()}
    loaded(scheduler, kept)

    def reload_down(self):
        calls.append("reload")
        raise InterfaceError(DETAIL)

    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", reload_down)
    assert scheduler.schedule is kept
    calls.clear()
    for _ in range(4):
        clock.advance(1)
        assert scheduler.schedule is kept
        scheduler._do_sync()  # the periodic save is skipped too
    assert calls == []
    clock.advance(1)  # 5 s after the failure: one more try, straight to the reload
    assert scheduler.schedule is kept
    assert calls == ["connections", "reload"]


def test_backoff_doubles_up_to_a_minute(scheduler, clock, monkeypatch):
    loaded(scheduler, {"a": SaveEntry()})
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down())
    delays = []
    for _ in range(7):
        scheduler.schedule  # noqa: B018 - the property does the work
        delays.append(scheduler._db_retry_at - clock.now)
        clock.advance(delays[-1])
    assert delays == [5, 10, 20, 40, 60, 60, 60]


def test_a_failed_change_check_starts_the_backoff(scheduler, clock, calls, monkeypatch, caplog):
    kept = {"a": SaveEntry()}
    loaded(scheduler, kept, full_sync_due=False)
    reloads = []
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", lambda self: reloads.append(1) or {})
    scheduler.Changes.fail = OperationalError(DETAIL)
    with caplog.at_level(logging.WARNING, logger="common.beat_scheduler"):
        assert scheduler.schedule is kept
    assert "OperationalError while checking for changes" in our_records(caplog)[0].getMessage()
    assert DETAIL not in caplog.text
    assert scheduler._db_retry_at == clock.now + 5

    calls.clear()
    clock.advance(4)
    assert scheduler.schedule is kept
    assert calls == []  # upstream would ask the database again on every tick

    scheduler.Changes.fail = None
    clock.advance(1)
    assert scheduler.schedule == {}
    assert reloads == [1]
    assert scheduler._db_retry_at is None


def test_first_load_failure_is_raised_for_setup_to_retry(scheduler, monkeypatch):
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down())
    with pytest.raises(OperationalError):
        scheduler.schedule  # noqa: B018


# --- startup --------------------------------------------------------------------------------


@pytest.fixture
def startup(monkeypatch, clock, settings, no_watchdog):
    settings.BEAT_STARTUP_DB_RETRY_SECONDS = 120
    record = {"sleeps": [], "exits": []}

    def fake_sleep(seconds):
        record["sleeps"].append(seconds)
        clock.advance(seconds)

    monkeypatch.setattr(bs, "_sleep", fake_sleep)
    monkeypatch.setattr(bs, "exit_process", record["exits"].append)
    return record


def test_startup_retries_then_exits_non_zero(scheduler, startup, monkeypatch, caplog):
    attempts = []

    def load_down(self):
        attempts.append(self._initial_read)
        raise OperationalError(DETAIL)

    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", load_down)
    scheduler._initial_read = True
    scheduler.setup_schedule()

    assert startup["sleeps"] == [5, 10, 20, 40, 45]
    assert len(attempts) == 6
    assert all(attempts)  # every attempt starts from a clean initial read
    assert startup["exits"] == [bs.STARTUP_EXIT_CODE]
    assert bs.STARTUP_EXIT_CODE != 0
    assert DETAIL not in caplog.text


def test_startup_recovers_when_the_database_returns(scheduler, startup, monkeypatch):
    results = [OperationalError(DETAIL), InterfaceError(DETAIL), None]

    def flaky(self):
        result = results.pop(0)
        if result is not None:
            raise result

    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", flaky)
    scheduler.setup_schedule()
    assert results == []
    assert startup["exits"] == []


def test_startup_retries_end_before_the_watchdog_deadline(scheduler, startup, monkeypatch, caplog):
    monkeypatch.setattr(beat_watchdog, "startup_time_left", lambda: 50.0)
    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", down())
    with caplog.at_level(logging.WARNING, logger="common.beat_scheduler"):
        scheduler.setup_schedule()
    assert startup["sleeps"] == [5, 10, 5]  # 20 s: 50 s left minus the 30 s margin
    assert startup["exits"] == [bs.STARTUP_EXIT_CODE]
    assert "BEAT_STARTUP_DB_RETRY_SECONDS (120s) doesn't end before" in caplog.text


def test_exit_process_raises_system_exit_with_the_code():
    with pytest.raises(SystemExit) as info:
        bs.exit_process(bs.STARTUP_EXIT_CODE)
    assert info.value.code == bs.STARTUP_EXIT_CODE


# --- the watchdog from setup ----------------------------------------------------------------


@pytest.fixture
def watchdog_on(settings, no_watchdog):
    settings.BEAT_WATCHDOG_ENABLED = True
    settings.CELERY_TASK_ALWAYS_EAGER = False
    settings.BEAT_WATCHDOG_STALL_SECONDS = 240
    settings.BEAT_WATCHDOG_STARTUP_SECONDS = 300
    settings.BEAT_WATCHDOG_CHECK_SECONDS = 15
    return settings


def test_setup_starts_the_watchdog_the_import_missed_and_logs_once(
    scheduler, watchdog_on, monkeypatch, caplog
):
    # argv[0] isn't `celery`, so the import-time start didn't run it.
    monkeypatch.setattr(sys, "argv", ["/app/bin/python", "/app/bin/run-beat", "beat"])
    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", lambda self: None)
    assert not beat_watchdog.is_running()
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        scheduler.setup_schedule()
        bs.ResilientDatabaseScheduler.setup_schedule(scheduler)
    assert beat_watchdog.is_running()
    lines = [r.getMessage() for r in caplog.records if r.name == "common.beat_watchdog"]
    assert lines == [
        "Beat watchdog running: restart after 240s without a completed tick (first tick "
        "within 300s)."
    ]


def test_setup_never_starts_the_watchdog_in_a_worker(scheduler, watchdog_on, monkeypatch, caplog):
    monkeypatch.setattr(sys, "argv", ["/app/.venv/bin/celery", "-A", "config", "worker", "-B"])
    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", lambda self: None)
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        scheduler.setup_schedule()
    assert not beat_watchdog.is_running()
    # Inside a worker the watchdog is meant to stay off: one info line, no warning.
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    infos = [r.getMessage() for r in caplog.records if r.name == "common.beat_watchdog"]
    assert len(infos) == 1
    assert "enabled but not running (beat runs inside a worker)" in infos[0]


# --- saving run times -----------------------------------------------------------------------


def test_sync_keeps_a_name_whose_save_failed(scheduler, clock, caplog):
    failing = SaveEntry(fail=OperationalError(DETAIL))
    loaded(scheduler, {"a": failing})
    scheduler._dirty = {"a"}
    scheduler.sync()
    assert scheduler._dirty == {"a"}
    assert scheduler._last_sync_failed is True
    assert scheduler._db_retry_at == clock.now + 5
    assert DETAIL not in caplog.text

    failing.fail = None
    scheduler.sync()
    assert scheduler._dirty == set()
    assert failing.saves == 1
    assert scheduler._last_sync_failed is False


def test_sync_keeps_every_unsaved_name_when_the_database_drops(scheduler, clock):
    loaded(scheduler, {name: SaveEntry(fail=InterfaceError(DETAIL)) for name in "abc"})
    scheduler._dirty = {"a", "b", "c"}
    scheduler.sync()
    assert scheduler._dirty == {"a", "b", "c"}


@pytest.mark.parametrize("error", [DataError, IntegrityError, ProgrammingError])
def test_an_error_on_one_entry_keeps_it_and_saves_the_others(scheduler, clock, error, caplog):
    bad = SaveEntry(fail=error(DETAIL))
    good = {name: SaveEntry() for name in "bcd"}
    loaded(scheduler, {"a": bad, **good})
    scheduler._dirty = {"a", "b", "c", "d"}
    scheduler.sync()
    assert scheduler._dirty == {"a"}
    assert [entry.saves for entry in good.values()] == [1, 1, 1]
    assert scheduler._last_sync_failed is False
    assert scheduler._db_retry_at is None  # the database works: no backoff, reloads go on
    assert DETAIL not in caplog.text


def test_long_unsaved_run_times_are_logged_as_an_error_once(scheduler, clock, caplog):
    failing = SaveEntry(fail=OperationalError(DETAIL))
    loaded(scheduler, {"a": failing})
    scheduler._dirty = {"a"}
    with caplog.at_level(logging.WARNING, logger="common.beat_scheduler"):
        for _ in range(15):  # 15 minutes of failing saves
            scheduler.sync()
            clock.advance(60)
    errors = our_records(caplog, logging.ERROR)
    assert len(errors) == 1
    assert "have not been saved for" in errors[0].getMessage()

    failing.fail = None
    scheduler.sync()
    assert scheduler._unsaved_since is None


def test_reload_is_skipped_while_run_times_are_unsaved(scheduler, clock, monkeypatch):
    reloads = []
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", lambda self: reloads.append(1) or {})
    failing = SaveEntry(fail=OperationalError(DETAIL))
    kept = {"a": failing}
    loaded(scheduler, kept)
    scheduler._dirty = {"a"}

    assert scheduler.schedule is kept  # the rows still hold the old run time: don't load them
    assert reloads == []
    assert scheduler._dirty == {"a"}
    assert scheduler._db_retry_at is not None
    assert scheduler._db_failures == 1  # one failure counted, not two

    failing.fail = None
    clock.advance(5)
    scheduler.schedule  # noqa: B018
    assert failing.saves == 1  # saved first, then reloaded
    assert reloads == [1]
    assert scheduler._dirty == set()


def test_periodic_save_is_skipped_while_backing_off_then_resumes(scheduler, clock):
    entry = SaveEntry()
    loaded(scheduler, {"a": entry})
    scheduler._db_retry_at = clock.now + 10
    scheduler._dirty = {"a"}
    scheduler._do_sync()
    assert entry.saves == 0
    assert scheduler._dirty == {"a"}
    clock.advance(10)
    scheduler._do_sync()
    assert entry.saves == 1
    assert scheduler._dirty == set()


# --- with the database ----------------------------------------------------------------------


def add_due_entry(name, *, minutes_ago=5):
    every_minute, _ = IntervalSchedule.objects.get_or_create(
        every=60, period=IntervalSchedule.SECONDS
    )
    before = timezone.now() - datetime.timedelta(minutes=minutes_ago)
    PeriodicTask.objects.create(
        name=name, task=f"beat-test.{name}", interval=every_minute, last_run_at=before
    )
    return before


def saved_run_time(name):
    return PeriodicTask.objects.get(name=name).last_run_at


def load_from_db(sched):
    sched._schedule = sched.all_as_schedule()
    sched._initial_read = False
    sched._last_full_sync = datetime.datetime.now()
    return sched


@pytest.fixture
def sends(scheduler, monkeypatch):
    sent = []
    # Task names that aren't registered go through send_task().
    monkeypatch.setattr(scheduler, "send_task", lambda name, *args, **kwargs: sent.append(name))
    return sent


@pytest.mark.django_db
def test_no_last_run_at_is_lost_when_save_fails(scheduler, monkeypatch):
    before = add_due_entry("entry")
    load_from_db(scheduler)
    entry = scheduler._schedule["entry"]
    assert entry.is_due().is_due

    scheduler.reserve(entry)  # what tick() does before sending it
    sent_at = entry.model.last_run_at
    assert sent_at > before

    real_save = ModelEntry.save
    monkeypatch.setattr(ModelEntry, "save", down())
    scheduler.sync()
    assert "entry" in scheduler._dirty
    assert saved_run_time("entry") == before

    monkeypatch.setattr(ModelEntry, "save", real_save)
    scheduler.sync()
    assert scheduler._dirty == set()
    assert saved_run_time("entry") == sent_at

    # A reload (or a restart) reads the saved run time: the entry isn't due again.
    reloaded = scheduler.all_as_schedule()["entry"]
    assert not reloaded.is_due().is_due


@pytest.mark.django_db
def test_a_failed_save_after_a_send_does_not_resend(scheduler, clock, sends, monkeypatch):
    before = add_due_entry("entry")
    load_from_db(scheduler)
    real_save = ModelEntry.save
    monkeypatch.setattr(ModelEntry, "save", down())

    assert scheduler.tick() == 0  # sent, then the save after the send failed
    assert sends == ["beat-test.entry"]
    sent_at = scheduler._schedule["entry"].model.last_run_at
    assert "entry" in scheduler._dirty
    assert saved_run_time("entry") == before

    for _ in range(3):  # beat goes on ticking, and doesn't send it again
        clock.advance(1)
        assert scheduler.tick() > 0
    assert sends == ["beat-test.entry"]

    monkeypatch.setattr(ModelEntry, "save", real_save)
    clock.advance(5)  # the backoff ends: the run time is saved, then the schedule reloaded
    scheduler.schedule  # noqa: B018
    assert scheduler._dirty == set()
    assert saved_run_time("entry") == sent_at
    assert scheduler.tick() > 0  # next run still a minute after the send, not now
    assert sends == ["beat-test.entry"]


@pytest.mark.django_db
def test_each_send_saves_its_run_time(scheduler, sends, monkeypatch):
    before = {name: add_due_entry(name) for name in ("first", "second")}
    load_from_db(scheduler)
    saves = []
    real_save = ModelEntry.save

    def counting_save(self):
        saves.append(self.name)
        real_save(self)

    monkeypatch.setattr(ModelEntry, "save", counting_save)

    assert scheduler.tick() == 0
    assert scheduler.tick() == 0
    assert sorted(sends) == ["beat-test.first", "beat-test.second"]
    assert [f"beat-test.{name}" for name in saves] == sends  # one save right after each send
    for name in ("first", "second"):
        assert saved_run_time(name) > before[name]
    assert scheduler._dirty == set()


# --- liveness -------------------------------------------------------------------------------


def test_each_tick_is_reported_to_the_watchdog(scheduler, monkeypatch):
    ticks = []
    monkeypatch.setattr(celery_beat.Scheduler, "tick", lambda self, *a, **k: 4.5)
    monkeypatch.setattr(beat_watchdog, "note_tick", lambda: ticks.append(1))
    assert scheduler.tick() == 4.5
    assert ticks == [1]
