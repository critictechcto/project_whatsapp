import ast
import logging
import os
import pathlib
import signal
import sys
import threading
from types import SimpleNamespace

import pytest
from celery import signals

from common import celery_watchdog as wd

SECRET_URL = "rediss://default:s3cr3t-pass@db-valkey.example.internal:25061/0"

SETTINGS = wd.WatchdogSettings(
    stall_seconds=240, check_seconds=30, startup_grace_seconds=120, probe_timeout_seconds=5
)


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Probe:
    """Answers with ``waiting`` messages, or raises BrokerUnreachable when ``down``."""

    def __init__(self, waiting: int = 0):
        self.waiting = waiting
        self.down = False
        self.calls = 0

    def __call__(self) -> wd.ProbeResult:
        self.calls += 1
        if self.down:
            raise wd.BrokerUnreachable("ConnectionError")
        return wd.ProbeResult(waiting=self.waiting, unacked=1)


class Harness:
    def __init__(self, *, waiting=0, busy=False, settings=SETTINGS):
        self.clock = Clock()
        self.probe = Probe(waiting)
        self.busy = busy
        self.stalls: list[wd.StallReport] = []
        self.watchdog = wd.Watchdog(
            settings=settings,
            probe=self.probe,
            is_busy=lambda: self.busy,
            on_stall=self.stalls.append,
            clock=self.clock,
        )

    def run_for(self, seconds: float, step: float | None = None) -> list[str]:
        """Advance the clock by check intervals for ``seconds``; the decisions made."""
        step = step or self.watchdog.settings.check_seconds
        decisions = []
        elapsed = 0.0
        while elapsed < seconds:
            self.clock.advance(step)
            elapsed += step
            decisions.append(self.watchdog.check())
            if decisions[-1] == wd.STALLED:
                break
        return decisions


def past_startup(harness: Harness) -> Harness:
    harness.clock.advance(SETTINGS.startup_grace_seconds)
    return harness


# --- decisions ------------------------------------------------------------------------------


def test_stall_is_detected_when_work_waits_and_nothing_is_received():
    h = past_startup(Harness(waiting=5))

    decisions = h.run_for(600)

    assert decisions[-1] == wd.STALLED
    assert len(h.stalls) == 1
    # The first check that saw work starts the count; the stall needs the full 240 s after it.
    assert h.stalls[0].stalled_seconds >= SETTINGS.stall_seconds
    assert h.stalls[0].stalled_seconds < SETTINGS.stall_seconds + SETTINGS.check_seconds
    assert h.stalls[0].waiting == 5


def test_no_stall_before_the_threshold():
    h = past_startup(Harness(waiting=5))

    decisions = h.run_for(SETTINGS.stall_seconds)

    assert wd.STALLED not in decisions
    assert h.stalls == []


def test_idle_queue_is_left_alone():
    h = past_startup(Harness(waiting=0))

    decisions = h.run_for(3600)

    assert set(decisions) == {wd.IDLE}
    assert h.stalls == []


def test_beat_down_means_no_messages_and_no_restart():
    # With the scheduler down nothing is published: the queue stays empty, the worker receives
    # nothing for hours, and that is fine.
    h = past_startup(Harness(waiting=0))
    h.watchdog.last_progress = h.clock() - 7200

    assert wd.STALLED not in h.run_for(7200)


def test_messages_being_received_reset_the_count():
    h = past_startup(Harness(waiting=50))  # a steady backlog the worker keeps working through

    decisions = []
    for _ in range(40):  # 20 minutes
        h.clock.advance(15)
        h.watchdog.note_progress()  # a message arrives between checks
        h.clock.advance(15)
        decisions.append(h.watchdog.check())

    assert wd.STALLED not in decisions


def test_a_burst_of_new_work_after_a_long_idle_time_is_not_a_stall():
    h = past_startup(Harness(waiting=0))
    h.run_for(3600)  # an hour with nothing to do and nothing received
    h.probe.waiting = 3  # beat publishes; the worker takes it within the next minute

    decisions = h.run_for(60)
    h.watchdog.note_progress()
    h.probe.waiting = 0
    decisions += h.run_for(600)

    assert wd.STALLED not in decisions


def test_busy_pool_with_long_tasks_is_left_alone():
    h = past_startup(Harness(waiting=8, busy=True))

    decisions = h.run_for(1800)

    assert set(decisions) == {wd.BUSY}
    assert h.stalls == []


def test_after_long_tasks_finish_the_full_threshold_applies_again():
    h = past_startup(Harness(waiting=8, busy=True))
    h.run_for(600)
    h.busy = False  # the tasks finished just now; the worker should take the next ones

    decisions = h.run_for(SETTINGS.stall_seconds)

    assert wd.STALLED not in decisions
    assert h.run_for(SETTINGS.check_seconds * 2)[-1] == wd.STALLED


def test_startup_grace_skips_the_broker_probe():
    h = Harness(waiting=5)

    decisions = h.run_for(110, step=10)  # checks at 10, 20 ... 110 s
    h.clock.advance(9.9)  # 119.9 s: still inside the 120 s grace
    decisions.append(h.watchdog.check())

    assert set(decisions) == {wd.STARTUP}
    assert h.probe.calls == 0

    h.clock.advance(0.1)  # 120 s: the grace is over and the broker is asked
    assert h.watchdog.check() == wd.WAITING
    assert h.probe.calls == 1


def test_broker_down_never_ends_the_worker(caplog):
    h = past_startup(Harness(waiting=5))
    h.probe.down = True

    with caplog.at_level(logging.WARNING, logger=wd.logger.name):
        decisions = h.run_for(3 * 3600)

    assert set(decisions) == {wd.BROKER_UNREACHABLE}
    assert h.stalls == []
    warnings = [r for r in caplog.records if "does not answer" in r.getMessage()]
    # One warning per broker_warning_seconds (300 s), not one per check.
    assert 30 <= len(warnings) <= 40


def test_after_the_broker_returns_the_full_threshold_applies_again():
    h = past_startup(Harness(waiting=5))
    h.run_for(200)  # work waiting, nothing received: 200 s counted
    h.probe.down = True
    h.run_for(600)
    h.probe.down = False

    decisions = h.run_for(SETTINGS.stall_seconds)

    assert wd.STALLED not in decisions


def test_run_stops_on_the_event_and_survives_errors(caplog):
    calls = []

    class Flaky(wd.Watchdog):
        def check(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            stop.set()
            return wd.IDLE

    settings = wd.WatchdogSettings(
        stall_seconds=0.2, check_seconds=0.01, startup_grace_seconds=0, probe_timeout_seconds=0.005
    )
    stop = threading.Event()
    watchdog = Flaky(settings=settings, probe=Probe(), is_busy=lambda: False, on_stall=print)

    with caplog.at_level(logging.ERROR, logger=wd.logger.name):
        watchdog.run(stop)

    assert len(calls) == 2
    assert "check failed" in caplog.text


# --- running tasks and their time limits ----------------------------------------------------


def request(started, hard=None, task_limit=None):
    return SimpleNamespace(
        time_start=started,
        time_limits=(hard, None),
        task=SimpleNamespace(time_limit=task_limit),
    )


def running(requests, *, now, default_hard_limit=300, grace=60):
    return wd.count_running_tasks(
        requests, now=now, default_hard_limit=default_hard_limit, grace=grace
    )


def test_running_task_inside_its_hard_limit_counts():
    now = 10_000.0
    assert running([request(now - 290, hard=300)], now=now) == 1


def test_task_past_its_hard_limit_and_grace_does_not_count():
    now = 10_000.0
    assert running([request(now - 400, hard=300)], now=now) == 0


def test_time_limit_falls_back_to_the_task_then_the_default():
    now = 10_000.0
    assert running([request(now - 100, task_limit=60)], now=now, default_hard_limit=None) == 1
    assert running([request(now - 130, task_limit=60)], now=now, default_hard_limit=None) == 0
    assert running([request(now - 350)], now=now, default_hard_limit=300) == 1
    assert running([request(now - 3000)], now=now, default_hard_limit=None) == 1


def test_requests_not_started_yet_do_not_count():
    assert running([request(None, hard=300)], now=1.0) == 0


def full(requests, *, pool_size=2, now=10_000.0):
    return wd.pool_is_full(requests, pool_size=pool_size, now=now, default_hard_limit=300, grace=60)


def test_pool_is_full_only_when_every_process_runs_a_task_in_its_limit():
    now = 10_000.0
    long_import = request(now - 600, hard=1860)  # contacts.import_csv runs up to 31 minutes
    other = request(now - 10, hard=300)
    stuck = request(now - 400, hard=300)

    assert full([long_import, other]) is True
    assert full([long_import]) is False  # the second process is free and should consume
    assert full([long_import, stuck]) is False  # past its limit: not a legitimate reason
    assert full([]) is False
    assert full([long_import], pool_size=1) is True


def test_unreadable_request_set_counts_as_full():
    class Changing:
        def __iter__(self):
            raise RuntimeError("Set changed size during iteration")

    assert running(Changing(), now=1.0) is None
    assert full(Changing()) is True


def test_pool_size_reads_the_pool_and_falls_back():
    assert wd.pool_size(SimpleNamespace(num_processes=3), fallback=2) == 3
    assert wd.pool_size(SimpleNamespace(num_processes=0), fallback=2) == 2
    assert wd.pool_size(SimpleNamespace(), fallback=2) == 2

    class Broken:
        @property
        def num_processes(self):
            raise AttributeError("_pool")

    assert wd.pool_size(Broken(), fallback=4) == 4


def test_one_long_task_does_not_hide_a_stall():
    # One process runs a 31-minute import, the other is free, work waits and nothing is
    # received: that is a stuck worker, not a busy one.
    now = [10_000.0]
    requests = [request(now[0] - 30, hard=1860)]
    h = past_startup(Harness(waiting=4))
    h.watchdog._is_busy = lambda: wd.pool_is_full(
        requests, pool_size=2, now=now[0], default_hard_limit=300, grace=60
    )

    decisions = h.run_for(600)

    assert decisions[-1] == wd.STALLED
    assert wd.BUSY not in decisions


# --- the broker probe -----------------------------------------------------------------------


class FakePipeline:
    def __init__(self, lengths, unacked):
        self.lengths = dict(lengths)
        self.unacked = unacked
        self.ops = []

    def llen(self, key):
        self.ops.append(("llen", key))

    def hlen(self, key):
        self.ops.append(("hlen", key))

    def execute(self):
        return [self.lengths.get(key, 0) if op == "llen" else self.unacked for op, key in self.ops]


class FakeRedis:
    def __init__(self, pipeline=None, error=None):
        self._pipeline = pipeline
        self.error = error
        self.closed = False

    def pipeline(self, transaction=True):
        if self.error:
            raise self.error
        return self._pipeline

    def close(self):
        self.closed = True


def test_queue_keys_cover_every_priority_level():
    assert wd.queue_keys(["default", "default"]) == [
        "default",
        "default\x06\x163",
        "default\x06\x166",
        "default\x06\x169",
    ]
    assert wd.queue_keys(["a"], sep="|", priority_steps=[0, 5]) == ["a", "a|5"]


def test_probe_sums_the_queue_lengths_and_closes_its_connection():
    pipeline = FakePipeline({"default": 3, "default\x06\x166": 2}, unacked=4)
    client = FakeRedis(pipeline)
    probe = wd.RedisQueueProbe(
        SECRET_URL, keys=wd.queue_keys(["default"]), timeout=5, client_factory=lambda: client
    )

    assert probe() == wd.ProbeResult(waiting=5, unacked=4)
    assert ("hlen", "unacked") in pipeline.ops
    assert client.closed


def test_probe_errors_carry_only_the_error_type():
    import redis

    client = FakeRedis(error=redis.ConnectionError(f"Error connecting to {SECRET_URL}"))
    probe = wd.RedisQueueProbe(
        SECRET_URL, keys=["default"], timeout=5, client_factory=lambda: client
    )

    with pytest.raises(wd.BrokerUnreachable) as excinfo:
        probe()

    assert str(excinfo.value) == "ConnectionError"
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__
    assert client.closed


def test_real_probe_uses_short_timeouts_no_retries_and_the_tls_options(monkeypatch):
    import ssl

    import redis

    seen = {}

    def from_url(url, **kwargs):
        seen.update(kwargs, url=url)
        return FakeRedis(FakePipeline({}, unacked=0))

    monkeypatch.setattr(redis.Redis, "from_url", staticmethod(from_url))
    probe = wd.RedisQueueProbe(
        SECRET_URL,
        keys=["default"],
        timeout=5,
        ssl_options={"ssl_cert_reqs": ssl.CERT_REQUIRED},
    )

    assert probe() == wd.ProbeResult(waiting=0, unacked=0)
    assert seen["socket_timeout"] == 5
    assert seen["socket_connect_timeout"] == 5
    assert seen["retry"].get_retries() == 0
    assert seen["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert "client_name" not in seen  # managed Valkey may refuse CLIENT SETNAME


@pytest.mark.parametrize(
    "error",
    [
        "redis.ConnectionError",
        "redis.TimeoutError",
        "redis.AuthenticationError",  # a ConnectionError subclass in redis-py
        "socket.timeout",
        "ssl.SSLError",
        "ConnectionResetError",
    ],
)
def test_connection_and_timeout_errors_mean_unreachable(error):
    import socket  # noqa: F401 - named in the parameters
    import ssl  # noqa: F401

    import redis  # noqa: F401

    exc_type = eval(error)  # noqa: S307 - fixed test parameters
    probe = wd.RedisQueueProbe(
        SECRET_URL,
        keys=["default"],
        timeout=5,
        client_factory=lambda: FakeRedis(error=exc_type(SECRET_URL)),
    )

    with pytest.raises(wd.BrokerUnreachable):
        probe()


@pytest.mark.parametrize(
    "error",
    ["redis.ResponseError", "redis.exceptions.NoPermissionError", "TypeError", "ValueError"],
)
def test_other_probe_errors_are_not_called_unreachable(error):
    import redis  # noqa: F401

    exc_type = eval(error)  # noqa: S307 - fixed test parameters
    probe = wd.RedisQueueProbe(
        SECRET_URL,
        keys=["default"],
        timeout=5,
        client_factory=lambda: FakeRedis(error=exc_type(f"WRONGTYPE at {SECRET_URL}")),
    )

    with pytest.raises(wd.ProbeFailed) as excinfo:
        probe()

    assert str(excinfo.value) == exc_type.__name__
    assert excinfo.value.__suppress_context__


def test_a_failing_probe_never_ends_the_worker_and_logs_an_error_now_and_then(caplog):
    h = past_startup(Harness(waiting=5))

    def failing():
        raise wd.ProbeFailed("ResponseError")

    h.watchdog._probe = failing

    with caplog.at_level(logging.WARNING, logger=wd.logger.name):
        decisions = h.run_for(3600)

    assert set(decisions) == {wd.PROBE_FAILED}
    assert h.stalls == []
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert 10 <= len(errors) <= 14  # one per 300 s, not one per check
    assert "ResponseError" in errors[0].getMessage()
    assert "does not answer" not in caplog.text  # not reported as a broker outage

    # Once the check works again, a stall needs the full threshold from scratch.
    h.watchdog._probe = h.probe
    assert wd.STALLED not in h.run_for(SETTINGS.stall_seconds)


# --- nothing secret in what it writes -------------------------------------------------------


def test_logs_and_the_stall_line_never_contain_the_broker_url(caplog):
    import redis

    probe = wd.RedisQueueProbe(
        SECRET_URL,
        keys=["default"],
        timeout=5,
        client_factory=lambda: FakeRedis(error=redis.ConnectionError(SECRET_URL)),
    )
    watchdog = wd.Watchdog(
        settings=SETTINGS, probe=probe, is_busy=lambda: False, on_stall=print, clock=Clock(0)
    )
    watchdog.started_at = -1000

    with caplog.at_level(logging.DEBUG):
        assert watchdog.check() == wd.BROKER_UNREACHABLE

    line = wd.stall_line(wd.StallReport(stalled_seconds=250, waiting=3, unacked=1), SETTINGS)
    for text in (caplog.text, line):
        assert "s3cr3t" not in text
        assert "example.internal" not in text
    assert "\n" not in line.rstrip("\n")  # one line


def test_thread_stacks_show_code_not_variables():
    ready = threading.Event()
    release = threading.Event()

    def holder():
        token = "s3cr3t-local-value"  # a local variable must never be printed
        ready.set()
        release.wait(5)
        return token

    thread = threading.Thread(target=holder, name="holder-thread")
    thread.start()
    try:
        ready.wait(5)
        text = wd.format_thread_stacks()
    finally:
        release.set()
        thread.join(5)

    assert 'Thread "holder-thread"' in text
    assert "release.wait(5)" in text
    assert "s3cr3t-local-value" not in text


# --- ending the worker ----------------------------------------------------------------------


REPORT = wd.StallReport(stalled_seconds=250, waiting=3, unacked=1)


def test_terminate_kills_every_child_then_exits():
    written, killed, exits = [], [], []

    wd.terminate_worker(
        REPORT,
        settings=SETTINGS,
        child_pids=lambda: [222, 111, os.getpid(), 111],
        write=written.append,
        kill=lambda pid, sig: killed.append((pid, sig)),
        exit_process=exits.append,
        stacks=lambda: "stacks\n",
        start_backstop=lambda exit_process: None,
    )

    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
    assert killed == [(111, sigkill), (222, sigkill)]  # never itself, each child once
    assert exits == [wd.EXIT_CODE]
    assert written[0].startswith("Celery worker watchdog: no message received for 250s")
    assert written[1] == "stacks\n"


def test_terminate_starts_the_backstop_before_writing_anything():
    events = []

    wd.terminate_worker(
        REPORT,
        settings=SETTINGS,
        child_pids=lambda: [5],
        write=lambda text: events.append("write"),
        kill=lambda pid, sig: events.append("kill"),
        exit_process=lambda code: events.append(f"exit {code}"),
        stacks=lambda: "",
        start_backstop=lambda exit_process: events.append("backstop"),
    )

    assert events == ["backstop", "write", "write", "kill", f"exit {wd.EXIT_CODE}"]


def test_backstop_exits_after_its_delay_even_if_writing_hangs(monkeypatch):
    monkeypatch.setattr(wd, "BACKSTOP_SECONDS", 0.05)
    exited = threading.Event()
    codes = []

    def exit_process(code):
        codes.append(code)
        exited.set()

    timer = wd._start_backstop(exit_process)

    assert timer.daemon
    assert exited.wait(5)
    assert codes == [wd.EXIT_CODE]


def test_terminate_still_kills_and_exits_when_writing_or_killing_fails():
    killed, exits = [], []

    def broken_write(text):
        raise OSError("stderr is gone")

    def kill(pid, sig):
        killed.append(pid)
        raise ProcessLookupError

    with pytest.raises(OSError):
        wd.terminate_worker(
            REPORT,
            settings=SETTINGS,
            child_pids=lambda: [5, 6],
            write=broken_write,
            kill=kill,
            exit_process=exits.append,
            start_backstop=lambda exit_process: None,
        )

    assert killed == [5, 6]
    assert exits == [wd.EXIT_CODE]


def test_terminate_exits_even_when_the_child_list_fails():
    exits = []

    def no_children():
        raise RuntimeError("pool gone")

    wd.terminate_worker(
        REPORT,
        settings=SETTINGS,
        child_pids=no_children,
        write=lambda text: None,
        kill=lambda pid, sig: None,
        exit_process=exits.append,
        stacks=lambda: "",
        start_backstop=lambda exit_process: None,
    )

    assert exits == [wd.EXIT_CODE]


def test_descendant_pids_walk_proc(tmp_path):
    tree = {10: 1, 11: 10, 12: 10, 13: 11, 20: 1, 21: 20}
    for pid, ppid in tree.items():
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "stat").write_text(f"{pid} (celery worker) S {ppid} 1 1 0", "ascii")
    (tmp_path / "self").mkdir()

    assert wd.descendant_pids(10, proc_root=str(tmp_path)) == {11, 12, 13}
    assert wd.descendant_pids(99, proc_root=str(tmp_path)) == set()
    assert wd.descendant_pids(10, proc_root=str(tmp_path / "missing")) == set()


def test_pool_pids_reads_billiard_processes():
    pool = SimpleNamespace(
        _pool=SimpleNamespace(_pool=[SimpleNamespace(pid=7), SimpleNamespace(pid=None)])
    )
    assert wd.pool_pids(pool) == {7}
    assert wd.pool_pids(None) == set()


# --- settings and wiring --------------------------------------------------------------------


def test_settings_validation():
    with pytest.raises(ValueError, match="2 x check_seconds"):
        wd.WatchdogSettings(stall_seconds=30, check_seconds=30)
    with pytest.raises(ValueError, match="positive"):
        wd.WatchdogSettings(check_seconds=0)
    with pytest.raises(ValueError, match="probe timeout"):
        wd.WatchdogSettings(check_seconds=10, stall_seconds=60, probe_timeout_seconds=10)


def test_settings_from_django(settings):
    settings.WORKER_WATCHDOG_ENABLED = False
    assert wd.WatchdogSettings.from_django(settings) is None

    settings.WORKER_WATCHDOG_ENABLED = True
    settings.WORKER_WATCHDOG_STALL_SECONDS = 20
    settings.WORKER_WATCHDOG_CHECK_SECONDS = 2
    settings.WORKER_WATCHDOG_STARTUP_GRACE_SECONDS = 5
    settings.WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS = 1
    assert wd.WatchdogSettings.from_django(settings) == wd.WatchdogSettings(
        stall_seconds=20, check_seconds=2, startup_grace_seconds=5, probe_timeout_seconds=1
    )


def test_defaults_on_in_production_settings_and_off_in_tests(settings):
    from config.settings import base

    assert settings.WORKER_WATCHDOG_ENABLED is False
    if "WORKER_WATCHDOG_ENABLED" not in os.environ:
        assert base.WORKER_WATCHDOG_ENABLED is True
    assert base.WORKER_WATCHDOG_STALL_SECONDS == 240.0
    assert base.WORKER_WATCHDOG_CHECK_SECONDS == 30.0
    # The defaults are a valid configuration.
    wd.WatchdogSettings(
        stall_seconds=base.WORKER_WATCHDOG_STALL_SECONDS,
        check_seconds=base.WORKER_WATCHDOG_CHECK_SECONDS,
        startup_grace_seconds=base.WORKER_WATCHDOG_STARTUP_GRACE_SECONDS,
        probe_timeout_seconds=base.WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS,
    )


def fake_consumer(*, eager=False, broker_url=SECRET_URL, prefork=True):
    from celery.concurrency import prefork as prefork_module
    from celery.concurrency import solo

    pool_cls = prefork_module.TaskPool if prefork else solo.TaskPool
    pool = pool_cls.__new__(pool_cls)
    conf = SimpleNamespace(
        task_always_eager=eager,
        broker_url=broker_url,
        broker_transport_options={"visibility_timeout": 3600},
        broker_use_ssl={"ssl_cert_reqs": 2},
        task_time_limit=300,
        worker_concurrency=2,
    )
    queue = SimpleNamespace(name="default")
    return SimpleNamespace(
        app=SimpleNamespace(conf=conf),
        pool=pool,
        task_consumer=SimpleNamespace(queues=[queue]),
    )


def test_build_watchdog_only_for_prefork_redis_non_eager():
    assert wd.build_watchdog(fake_consumer(eager=True), SETTINGS) is None
    assert wd.build_watchdog(fake_consumer(prefork=False), SETTINGS) is None
    assert wd.build_watchdog(fake_consumer(broker_url="memory://"), SETTINGS) is None

    watchdog = wd.build_watchdog(fake_consumer(), SETTINGS)

    assert isinstance(watchdog, wd.Watchdog)
    probe = watchdog._probe
    assert probe._keys[0] == "default"
    assert probe._ssl_options == {"ssl_cert_reqs": 2}
    assert probe._timeout == SETTINGS.probe_timeout_seconds


def test_built_watchdog_is_busy_only_when_every_pool_process_runs_a_task(monkeypatch):
    from celery.worker import state

    consumer = fake_consumer()
    consumer.pool._pool = SimpleNamespace(_processes=2)  # TaskPool.num_processes reads this
    watchdog = wd.build_watchdog(consumer, SETTINGS)
    now = wd.time.time()
    long_import = request(now - 600, hard=1860)

    monkeypatch.setattr(state, "active_requests", [long_import])
    assert watchdog._is_busy() is False

    monkeypatch.setattr(state, "active_requests", [long_import, request(now - 5, hard=300)])
    assert watchdog._is_busy() is True


def test_start_does_nothing_when_disabled(settings):
    settings.WORKER_WATCHDOG_ENABLED = False

    assert wd.start(fake_consumer()) is None
    assert wd._watchdog is None


def test_start_runs_one_thread_and_stop_ends_it(settings, monkeypatch):
    settings.WORKER_WATCHDOG_ENABLED = True
    built = wd.Watchdog(
        settings=SETTINGS, probe=Probe(), is_busy=lambda: False, on_stall=print, clock=Clock()
    )
    monkeypatch.setattr(wd, "build_watchdog", lambda consumer, s: built)
    monkeypatch.setattr(wd, "_watchdog", None)
    try:
        thread = wd.start(fake_consumer())
        assert thread is not None and thread.daemon
        assert wd.start(fake_consumer()) is None  # worker_ready again: still one thread
    finally:
        wd.stop()
    thread.join(5)
    assert not thread.is_alive()
    assert wd._watchdog is None


def test_progress_signals_from_celery_reach_the_watchdog(monkeypatch):
    clock = Clock()
    watchdog = wd.Watchdog(
        settings=SETTINGS, probe=Probe(), is_busy=lambda: False, on_stall=print, clock=clock
    )
    monkeypatch.setattr(wd, "_watchdog", watchdog)
    wd.connect_signals()  # idempotent: config/celery.py connected them already

    for progress_signal in (signals.task_received, signals.task_revoked):
        clock.advance(10)
        progress_signal.send(sender=None, request=None)
        assert watchdog.last_progress == clock.now


def test_config_celery_connects_the_watchdog():
    import config.celery  # noqa: F401 - importing it connects the signals

    assert any(receiver is wd._on_worker_ready for _, receiver in signals.worker_ready.receivers)
    assert any(receiver is wd._note_progress for _, receiver in signals.task_received.receivers)


def test_module_is_import_light():
    # config/celery.py imports it before Django is set up: only the standard library at the top.
    tree = ast.parse(pathlib.Path(wd.__file__).read_text(encoding="utf-8"))
    top_level = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level.add(node.module.split(".")[0])
    assert top_level <= set(sys.stdlib_module_names) | {"__future__"}
