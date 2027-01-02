import datetime
import logging

import environ
import pytest
from celery import beat as celery_beat
from celery.utils.imports import symbol_by_name
from django.conf import settings as django_settings
from django.db.utils import InterfaceError, OperationalError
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


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(bs, "_monotonic", clock)
    return clock


@pytest.fixture
def scheduler():
    sched = bs.ResilientDatabaseScheduler(app=celery_app, lazy=True)
    yield sched
    sched._finalize.cancel()  # don't run sync() when the object is collected


def loaded(sched, schedule):
    """Put ``sched`` in the state after a successful first load, with a full sync now due."""
    sched._schedule = schedule
    sched._initial_read = False
    sched._last_full_sync = datetime.datetime.now() - datetime.timedelta(minutes=6)
    sched._heap = ["old heap"]
    return sched


class SaveEntry:
    """A schedule entry whose save() fails while ``fail`` is set."""

    def __init__(self, fail=None):
        self.fail = fail
        self.saves = 0

    def save(self):
        if self.fail is not None:
            raise self.fail
        self.saves += 1


# --- wiring ---------------------------------------------------------------------------------


def test_celery_uses_the_resilient_scheduler():
    assert symbol_by_name(django_settings.CELERY_BEAT_SCHEDULER) is bs.ResilientDatabaseScheduler
    assert celery_app.conf.beat_scheduler == django_settings.CELERY_BEAT_SCHEDULER
    assert issubclass(bs.ResilientDatabaseScheduler, DatabaseScheduler)


def test_connect_timeout_is_set_for_every_process():
    timeout = django_settings.DATABASES["default"]["OPTIONS"]["connect_timeout"]
    assert isinstance(timeout, int)
    assert 2 <= timeout <= 30


def test_connect_timeout_in_the_database_url_is_read_as_an_option():
    # base.py only sets a default (setdefault), so a value from the URL query wins.
    config = environ.Env.db_url_config("postgres://u:p@localhost:5432/d?connect_timeout=3")
    assert config["OPTIONS"] == {"connect_timeout": 3}


# --- reloads --------------------------------------------------------------------------------


def test_reload_failure_keeps_the_schedule_and_recovers(scheduler, clock, monkeypatch, caplog):
    kept = {"a": SaveEntry()}
    loaded(scheduler, kept)
    monkeypatch.setattr(DatabaseScheduler, "schedule_changed", lambda self: False)

    def down(self):
        raise OperationalError(DETAIL)

    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down)
    with caplog.at_level(logging.WARNING, logger="common.beat_scheduler"):
        assert scheduler.schedule is kept
    assert scheduler._reload_retry_at == clock.now + 5
    assert scheduler._heap == ["old heap"]  # beat keeps ticking from its current heap
    records = [r for r in caplog.records if r.name == "common.beat_scheduler"]
    assert len(records) == 1
    assert "OperationalError" in records[0].getMessage()
    assert DETAIL not in caplog.text

    fresh = {"a": SaveEntry(), "b": SaveEntry()}
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", lambda self: fresh)
    clock.advance(5)
    assert scheduler.schedule is fresh
    assert scheduler._reload_retry_at is None
    assert scheduler._reload_failures == 0
    assert scheduler._heap == []  # rebuilt from the fresh schedule on the next tick
    assert scheduler._heap_invalidated is True


def test_no_database_use_while_backing_off(scheduler, clock, monkeypatch):
    kept = {"a": SaveEntry()}
    loaded(scheduler, kept)
    calls = []

    def down(self):
        calls.append("reload")
        raise InterfaceError(DETAIL)

    def changed(self):
        calls.append("changed")
        return False

    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down)
    monkeypatch.setattr(DatabaseScheduler, "schedule_changed", changed)
    monkeypatch.setattr(bs, "close_old_connections", lambda: calls.append("connections"))
    assert scheduler.schedule is kept
    calls.clear()
    for _ in range(4):
        clock.advance(1)
        assert scheduler.schedule is kept
    assert calls == []
    clock.advance(1)  # 5 s after the failure: one more try
    assert scheduler.schedule is kept
    assert calls.count("reload") == 1


def test_reload_backoff_doubles_up_to_a_minute(scheduler, clock, monkeypatch):
    loaded(scheduler, {"a": SaveEntry()})
    monkeypatch.setattr(DatabaseScheduler, "schedule_changed", lambda self: False)

    def down(self):
        raise OperationalError(DETAIL)

    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down)
    delays = []
    for _ in range(7):
        scheduler.schedule  # noqa: B018 - the property does the work
        delays.append(scheduler._reload_retry_at - clock.now)
        clock.advance(delays[-1])
    assert delays == [5, 10, 20, 40, 60, 60, 60]


def test_first_load_failure_is_raised_for_setup_to_retry(scheduler, monkeypatch):
    def down(self):
        raise OperationalError(DETAIL)

    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", down)
    with pytest.raises(OperationalError):
        scheduler.schedule  # noqa: B018


# --- startup --------------------------------------------------------------------------------


def test_startup_retries_then_exits_non_zero(scheduler, clock, monkeypatch, settings, caplog):
    settings.BEAT_STARTUP_DB_RETRY_SECONDS = 120
    attempts, sleeps, exits = [], [], []

    def down(self):
        attempts.append(self._initial_read)
        raise OperationalError(DETAIL)

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)

    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", down)
    monkeypatch.setattr(bs, "_sleep", fake_sleep)
    monkeypatch.setattr(bs, "exit_process", exits.append)
    scheduler._initial_read = True
    scheduler.setup_schedule()

    assert sleeps == [5, 10, 20, 40, 45]
    assert len(attempts) == 6
    assert all(attempts)  # every attempt starts from a clean initial read
    assert exits == [bs.STARTUP_EXIT_CODE]
    assert bs.STARTUP_EXIT_CODE != 0
    assert DETAIL not in caplog.text


def test_startup_recovers_when_the_database_returns(scheduler, clock, monkeypatch, settings):
    settings.BEAT_STARTUP_DB_RETRY_SECONDS = 120
    results = [OperationalError(DETAIL), InterfaceError(DETAIL), None]
    exits = []

    def flaky(self):
        result = results.pop(0)
        if result is not None:
            raise result

    monkeypatch.setattr(DatabaseScheduler, "setup_schedule", flaky)
    monkeypatch.setattr(bs, "_sleep", clock.advance)
    monkeypatch.setattr(bs, "exit_process", exits.append)
    scheduler.setup_schedule()
    assert results == []
    assert exits == []


def test_exit_process_raises_system_exit_with_the_code():
    with pytest.raises(SystemExit) as info:
        bs.exit_process(bs.STARTUP_EXIT_CODE)
    assert info.value.code == bs.STARTUP_EXIT_CODE


# --- saving run times -----------------------------------------------------------------------


def test_sync_keeps_a_name_whose_save_failed(scheduler, monkeypatch, caplog):
    monkeypatch.setattr(bs, "close_old_connections", lambda: None)
    failing = SaveEntry(fail=OperationalError(DETAIL))
    scheduler._schedule = {"a": failing}
    scheduler._dirty = {"a"}
    scheduler.sync()
    assert scheduler._dirty == {"a"}
    assert scheduler._last_sync_failed is True
    assert DETAIL not in caplog.text

    failing.fail = None
    scheduler.sync()
    assert scheduler._dirty == set()
    assert failing.saves == 1
    assert scheduler._last_sync_failed is False


def test_sync_keeps_every_unsaved_name_when_the_database_drops(scheduler, monkeypatch):
    monkeypatch.setattr(bs, "close_old_connections", lambda: None)
    scheduler._schedule = {name: SaveEntry(fail=InterfaceError(DETAIL)) for name in "abc"}
    scheduler._dirty = {"a", "b", "c"}
    scheduler.sync()
    assert scheduler._dirty == {"a", "b", "c"}


def test_reload_is_skipped_while_run_times_are_unsaved(scheduler, clock, monkeypatch):
    monkeypatch.setattr(bs, "close_old_connections", lambda: None)
    monkeypatch.setattr(DatabaseScheduler, "schedule_changed", lambda self: False)
    reloads = []
    monkeypatch.setattr(DatabaseScheduler, "all_as_schedule", lambda self: reloads.append(1) or {})
    failing = SaveEntry(fail=OperationalError(DETAIL))
    kept = {"a": failing}
    loaded(scheduler, kept)
    scheduler._dirty = {"a"}

    assert scheduler.schedule is kept  # the rows still hold the old run time: don't load them
    assert reloads == []
    assert scheduler._dirty == {"a"}
    assert scheduler._reload_retry_at is not None

    failing.fail = None
    clock.advance(5)
    scheduler.schedule  # noqa: B018
    assert failing.saves == 1  # saved first, then reloaded
    assert reloads == [1]
    assert scheduler._dirty == set()


@pytest.mark.django_db
def test_no_last_run_at_is_lost_when_save_fails(scheduler, monkeypatch):
    every_minute = IntervalSchedule.objects.create(every=60, period=IntervalSchedule.SECONDS)
    before = timezone.now() - datetime.timedelta(minutes=5)
    PeriodicTask.objects.create(
        name="beat-test-entry",
        task="common.send_heartbeat",
        interval=every_minute,
        last_run_at=before,
    )
    scheduler._schedule = scheduler.all_as_schedule()
    scheduler._initial_read = False
    entry = scheduler._schedule["beat-test-entry"]
    assert entry.is_due().is_due

    scheduler.reserve(entry)  # what tick() does before sending it
    sent_at = entry.model.last_run_at
    assert sent_at > before

    real_save = ModelEntry.save

    def down(self):
        raise OperationalError(DETAIL)

    monkeypatch.setattr(ModelEntry, "save", down)
    scheduler.sync()
    assert "beat-test-entry" in scheduler._dirty
    assert PeriodicTask.objects.get(name="beat-test-entry").last_run_at == before

    monkeypatch.setattr(ModelEntry, "save", real_save)
    scheduler.sync()
    assert scheduler._dirty == set()
    assert PeriodicTask.objects.get(name="beat-test-entry").last_run_at == sent_at

    # A reload (or a restart) reads the saved run time: the entry isn't due again.
    reloaded = scheduler.all_as_schedule()["beat-test-entry"]
    assert not reloaded.is_due().is_due


# --- liveness -------------------------------------------------------------------------------


def test_each_tick_is_reported_to_the_watchdog(scheduler, monkeypatch):
    ticks = []
    monkeypatch.setattr(celery_beat.Scheduler, "tick", lambda self, *a, **k: 4.5)
    monkeypatch.setattr(beat_watchdog, "note_tick", lambda: ticks.append(1))
    assert scheduler.tick() == 4.5
    assert ticks == [1]
