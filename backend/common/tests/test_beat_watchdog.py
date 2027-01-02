import logging
import socket
import threading

import pytest
from django.db.backends.base.base import BaseDatabaseWrapper

from common import beat_watchdog as bw

SETTINGS = bw.BeatWatchdogSettings(stall_seconds=240, startup_seconds=300, check_seconds=15)


@pytest.fixture(autouse=True)
def reset_watchdog():
    """Each test starts and ends with no watchdog in this process (stops any thread started)."""
    bw.stop()
    yield
    thread = bw._thread
    bw.stop()
    if thread is not None:
        thread.join(timeout=5)


@pytest.fixture
def enabled(settings):
    settings.BEAT_WATCHDOG_ENABLED = True
    settings.CELERY_TASK_ALWAYS_EAGER = False
    settings.BEAT_WATCHDOG_STALL_SECONDS = 240
    settings.BEAT_WATCHDOG_STARTUP_SECONDS = 300
    settings.BEAT_WATCHDOG_CHECK_SECONDS = 15
    return settings


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_watchdog(clock, stalls):
    return bw.BeatWatchdog(settings=SETTINGS, on_stall=stalls.append, clock=clock)


class FakeStop:
    """Stands in for threading.Event in run(): each wait() advances the fake clock instead of
    sleeping, and ``rounds`` waits return False before one returns True."""

    def __init__(self, clock, rounds):
        self.clock = clock
        self.rounds = rounds
        self.waits = []

    def wait(self, seconds):
        self.waits.append(seconds)
        self.clock.advance(seconds)
        self.rounds -= 1
        return self.rounds < 0


def test_stalled_tick_triggers_the_exit():
    clock, stalls = Clock(), []
    watchdog = make_watchdog(clock, stalls)
    watchdog.note_tick()
    clock.advance(239)
    assert watchdog.check() == bw.OK
    clock.advance(2)
    assert watchdog.check() == bw.STALLED
    assert len(stalls) == 1
    assert stalls[0].phase == "tick"
    assert stalls[0].seconds == pytest.approx(241)
    assert stalls[0].limit == 240


def test_healthy_slow_ticks_never_trigger():
    clock, stalls = Clock(), []
    watchdog = make_watchdog(clock, stalls)
    # A tick every 5 s, then slow ones of two and almost four minutes (failing database, a
    # broker publish that retries): none reaches the limit.
    for gap in [5] * 20 + [120, 5, 235, 5]:
        clock.advance(gap)
        watchdog.note_tick()
        assert watchdog.check() == bw.OK
    assert stalls == []


def test_first_tick_has_its_own_startup_deadline():
    clock, stalls = Clock(), []
    watchdog = make_watchdog(clock, stalls)
    clock.advance(299)
    assert watchdog.check() == bw.STARTUP
    clock.advance(2)
    assert watchdog.check() == bw.STALLED
    assert stalls[0].phase == "startup"


def test_slow_startup_within_the_deadline_then_normal_ticks():
    clock, stalls = Clock(), []
    watchdog = make_watchdog(clock, stalls)
    clock.advance(280)  # imports, a startup schedule load that retried, the broker connect
    watchdog.note_tick()
    clock.advance(200)  # longer than the startup allowance is left, shorter than the tick limit
    assert watchdog.check() == bw.OK
    assert stalls == []


def test_run_loop_stops_after_a_stall_without_sleeping():
    clock, stalls = Clock(), []
    watchdog = make_watchdog(clock, stalls)
    watchdog.note_tick()
    stop = FakeStop(clock, rounds=100)
    watchdog.run(stop)
    assert len(stalls) == 1
    # 240 s limit, a check every 15 s: ends on the 16th check.
    assert len(stop.waits) == 16
    assert set(stop.waits) == {15}


def test_run_loop_survives_a_failing_check(caplog):
    clock = Clock()
    calls = []

    def on_stall(report):
        calls.append(report)
        raise RuntimeError("boom")

    watchdog = bw.BeatWatchdog(settings=SETTINGS, on_stall=on_stall, clock=clock)
    watchdog.note_tick()
    clock.advance(300)
    watchdog.run(FakeStop(clock, rounds=2))
    assert len(calls) == 2
    assert "trying again later" in caplog.text


def test_watchdog_uses_no_database_or_network(monkeypatch):
    touched = []

    def forbidden(name):
        def _raise(*args, **kwargs):
            touched.append(name)
            raise AssertionError(f"watchdog used {name}")

        return _raise

    monkeypatch.setattr(socket, "getaddrinfo", forbidden("getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", forbidden("create_connection"))
    monkeypatch.setattr(socket.socket, "connect", forbidden("socket.connect"))
    monkeypatch.setattr(BaseDatabaseWrapper, "ensure_connection", forbidden("database"))
    monkeypatch.setattr(BaseDatabaseWrapper, "connect", forbidden("database connect"))

    clock, exits, written = Clock(), [], []

    def on_stall(report):
        bw.terminate_beat(
            report,
            write=written.append,
            exit_process=exits.append,
            stacks=lambda: "stacks\n",
            start_backstop=lambda exit_process: None,
        )

    watchdog = bw.BeatWatchdog(settings=SETTINGS, on_stall=on_stall, clock=clock)
    watchdog.run(FakeStop(clock, rounds=10))  # startup phase
    watchdog.note_tick()
    watchdog.run(FakeStop(clock, rounds=100))  # through to the stall and the exit path
    assert touched == []
    assert exits == [bw.EXIT_CODE]


def test_terminate_writes_one_line_then_exits_even_if_writing_fails():
    exits, backstops = [], []

    def broken_write(text):
        raise OSError("stderr closed")

    with pytest.raises(OSError):
        bw.terminate_beat(
            bw.StallReport("tick", 250, 240),
            write=broken_write,
            exit_process=exits.append,
            stacks=lambda: "",
            start_backstop=backstops.append,
        )
    assert exits == [bw.EXIT_CODE]
    assert backstops == [exits.append]


def test_stall_line_is_plain():
    line = bw.stall_line(bw.StallReport("tick", 250.4, 240))
    assert line == (
        "Celery beat watchdog: beat's scheduler has not finished a tick for 250s (limit 240s). "
        f"Ending beat (exit {bw.EXIT_CODE}) so the platform restarts it. Thread stacks follow.\n"
    )
    assert "first scheduler tick" in bw.stall_line(bw.StallReport("startup", 301, 300))


def test_exit_code_differs_from_the_worker_watchdog():
    from common import celery_watchdog

    assert bw.EXIT_CODE != celery_watchdog.EXIT_CODE


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["/app/.venv/bin/celery", "-A", "config", "beat", "-l", "info"], True),
        (["celery", "beat"], True),
        (["/usr/lib/python3/site-packages/celery/__main__.py", "-A", "config", "beat"], True),
        (["/app/.venv/bin/celery", "-A", "config", "worker", "-l", "info"], False),
        (["/app/.venv/bin/celery", "-A", "config", "worker", "-B"], False),
        (["/app/.venv/bin/daphne", "config.asgi:application"], False),
        (["manage.py", "migrate"], False),
        (["/app/.venv/bin/pytest"], False),
        ([], False),
    ],
)
def test_is_beat_command(argv, expected):
    assert bw.is_beat_command(argv) is expected


def test_start_is_a_no_op_outside_beat():
    assert bw.start(argv=["/app/.venv/bin/celery", "-A", "config", "worker"]) is None
    assert bw._watchdog is None


def test_start_is_off_in_tests():
    # config.settings.test sets BEAT_WATCHDOG_ENABLED = False.
    assert bw.start(argv=["celery", "-A", "config", "beat"]) is None
    assert bw._watchdog is None


def test_start_runs_one_daemon_thread_per_process(enabled):
    thread = bw.start(argv=["celery", "-A", "config", "beat"])
    assert isinstance(thread, threading.Thread)
    assert thread.daemon
    assert bw.is_running()
    assert bw.start(argv=["celery", "-A", "config", "beat"]) is None
    bw.note_tick()
    assert bw._watchdog.last_tick is not None
    bw.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_start_is_off_in_eager_mode(enabled):
    enabled.CELERY_TASK_ALWAYS_EAGER = True
    assert bw.start(argv=["celery", "-A", "config", "beat"]) is None
    assert bw.start(argv=["celery", "-A", "config", "beat"], require_program=False) is None


def test_scheduler_start_does_not_depend_on_argv0(enabled):
    # A launcher whose argv[0] isn't `celery`: the import-time start misses it ...
    argv = ["/app/bin/python", "/app/bin/run-beat", "-A", "config", "beat"]
    assert bw.start(argv=argv) is None
    # ... and the scheduler's own start catches it.
    assert bw.start(argv=argv, require_program=False) is not None
    assert bw.is_running()


@pytest.mark.parametrize(
    "argv",
    [
        ["/app/.venv/bin/celery", "-A", "config", "worker", "-B"],
        ["/app/.venv/bin/celery", "-A", "config", "worker", "--beat", "-l", "info"],
    ],
)
def test_never_starts_inside_a_worker(enabled, argv, caplog):
    assert bw.start(argv=argv) is None
    assert bw.start(argv=argv, require_program=False) is None
    assert not bw.is_running()
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        bw.report_status()
    assert "enabled but not running (beat runs inside a worker)" in caplog.text


def test_status_line_is_logged_once_when_running(enabled, caplog):
    bw.start(argv=["celery", "-A", "config", "beat"])
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        bw.report_status()
        bw.report_status()
    lines = [r.getMessage() for r in caplog.records if r.name == "common.beat_watchdog"]
    assert lines == [
        "Beat watchdog running: restart after 240s without a completed tick (first tick "
        "within 300s)."
    ]


def test_status_warns_when_enabled_but_not_running(enabled, caplog, monkeypatch):
    enabled.BEAT_WATCHDOG_CHECK_SECONDS = 200  # invalid: more than half the stall limit
    monkeypatch.setattr(bw.sys, "argv", ["celery", "-A", "config", "beat"])
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        bw.start_safely(require_program=False)
        bw.report_status()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "enabled but not running (it could not start)" in warnings[0].getMessage()


def test_status_says_off_when_disabled(caplog):
    with caplog.at_level(logging.INFO, logger="common.beat_watchdog"):
        bw.report_status()
    assert "Beat watchdog off" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_startup_time_left(enabled, monkeypatch):
    clock = Clock()
    bw._watchdog = bw.BeatWatchdog(settings=SETTINGS, on_stall=lambda report: None, clock=clock)
    clock.advance(100)
    assert bw.startup_time_left() == 200
    bw.note_tick()
    assert bw.startup_time_left() is None


def test_startup_time_left_without_a_watchdog():
    assert bw.startup_time_left() is None


def test_fork_child_starts_its_own_thread(enabled, monkeypatch):
    monkeypatch.setattr(bw.sys, "argv", ["/app/.venv/bin/celery", "-A", "config", "beat"])
    parent_thread = bw.start()
    assert parent_thread is not None
    parent_watchdog, parent_stop = bw._watchdog, bw._stop
    try:
        bw._after_fork_in_child()  # what os.register_at_fork runs in the child
        assert bw._watchdog is not None
        assert bw._watchdog is not parent_watchdog
        assert bw._thread is not parent_thread
        assert bw.is_running()
    finally:
        # In a real fork the parent's thread isn't in the child; here it is, so end it.
        parent_stop.set()
        parent_thread.join(timeout=5)
    assert not parent_thread.is_alive()


def test_fork_child_of_a_process_without_watchdog_starts_nothing(enabled):
    bw._after_fork_in_child()
    assert bw._watchdog is None


def test_note_tick_without_a_watchdog_is_harmless():
    bw.note_tick()


def test_settings_from_django(settings):
    settings.BEAT_WATCHDOG_ENABLED = True
    settings.BEAT_WATCHDOG_STALL_SECONDS = 300
    settings.BEAT_WATCHDOG_STARTUP_SECONDS = 400
    settings.BEAT_WATCHDOG_CHECK_SECONDS = 20
    assert bw.BeatWatchdogSettings.from_django(settings) == bw.BeatWatchdogSettings(
        stall_seconds=300, startup_seconds=400, check_seconds=20
    )
    settings.BEAT_WATCHDOG_ENABLED = False
    assert bw.BeatWatchdogSettings.from_django(settings) is None


def test_settings_defaults_in_base():
    from config.settings import base

    assert base.BEAT_WATCHDOG_ENABLED is True
    assert base.BEAT_WATCHDOG_STALL_SECONDS == 240
    assert base.BEAT_WATCHDOG_STARTUP_SECONDS == 300
    assert base.BEAT_STARTUP_DB_RETRY_SECONDS < base.BEAT_WATCHDOG_STARTUP_SECONDS
    bw.BeatWatchdogSettings(
        stall_seconds=base.BEAT_WATCHDOG_STALL_SECONDS,
        startup_seconds=base.BEAT_WATCHDOG_STARTUP_SECONDS,
        check_seconds=base.BEAT_WATCHDOG_CHECK_SECONDS,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"stall_seconds": 0},
        {"startup_seconds": -1},
        {"check_seconds": 0},
        {"stall_seconds": 20, "check_seconds": 15},
    ],
)
def test_invalid_settings_are_refused(kwargs):
    with pytest.raises(ValueError):
        bw.BeatWatchdogSettings(**kwargs)
