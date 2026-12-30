"""Drive a real prefork Celery worker against a real Redis to check the worker watchdog.

CI only (Linux, a Redis service on 127.0.0.1:6379, passwordless sudo for iptables):

    DJANGO_SETTINGS_MODULE=tests.worker_watchdog.settings \\
        uv run python -m tests.worker_watchdog.drive idle busy broker-down stall stall-blocked
    ... drive halfopen-baseline halfopen

Scenarios (thresholds from settings.py: stall 12 s, checks every 1 s, 3 s startup grace):

* ``idle``: no work for well past the threshold; the worker must stay up and stop cleanly.
* ``busy``: both pool processes run 30 s tasks while more work waits; nothing is received for
  far longer than the threshold, but the tasks are inside their time limit: no restart.
* ``broker-down``: Redis is stopped for 30 s; the watchdog must not end the worker.
* ``stall``: the worker's established Redis connections are blackholed with iptables (packets
  dropped, no RST: a half-open connection), then work is queued. The watchdog must end the
  worker with exit 70, print the thread stacks and leave no pool process behind.
* ``stall-blocked``: the same with the broker options production had before this branch (no
  socket timeout) and a task finishing on the dead connection, so its acks_late ack blocks the
  main thread in a socket read. The watchdog must still end the worker (it runs in a thread).
* ``halfopen-baseline``: the same blackhole with the watchdog off and the broker options
  production had before this branch (only ``visibility_timeout``). Report only, capped at 300 s.
* ``halfopen``: the same with the current broker options (timeouts, keepalive). Report only.
  Both say whether the worker got over the dead connection by itself and how long it took, and
  never fail the job.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import redis

from common.celery_watchdog import EXIT_CODE, descendant_pids

BROKER_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
REDIS_CONTAINER = os.environ.get("WATCHDOG_CI_REDIS_CONTAINER", "")
LOG_DIR = Path(os.environ.get("WATCHDOG_CI_LOG_DIR", "watchdog-logs"))
STALL_LINE = "Celery worker watchdog: no message received"
WATCHDOG_STARTED = "Celery worker watchdog started"
QUEUE = "default"


class ScenarioFailed(AssertionError):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ScenarioFailed(message)


def notice(title: str, message: str) -> None:
    print(f"::notice title={title}::{message}", flush=True)


class Worker:
    def __init__(self, name: str, *, watchdog: bool = True, env: dict[str, str] | None = None):
        self.name = name
        LOG_DIR.mkdir(exist_ok=True)
        self.log_path = LOG_DIR / f"{name}.log"
        env = {
            **os.environ,
            "WORKER_WATCHDOG_ENABLED": "true" if watchdog else "false",
            **(env or {}),
        }
        self.log_file = self.log_path.open("w")
        self.proc = subprocess.Popen(  # noqa: S603 - fixed arguments
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "config",
                "worker",
                "-l",
                "info",
                "-P",
                "prefork",
                "--concurrency",
                "2",
                "-n",
                f"{name}@%h",
            ],
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,  # its own process group, so cleanup never hits the driver
        )
        self.pid = self.proc.pid

    def log(self) -> str:
        return self.log_path.read_text(errors="replace")

    def wait_for_log(self, text: str, timeout: float, count: int = 1) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.log().count(text) >= count:
                return True
            if self.proc.poll() is not None:
                return self.log().count(text) >= count
            time.sleep(0.5)
        return False

    def wait_ready(self) -> None:
        check(self.wait_for_log(" ready.", 90), f"{self.name}: the worker never became ready")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def children(self) -> set[int]:
        return descendant_pids(self.pid)

    def stop(self) -> int | None:
        """Warm shutdown, then SIGKILL the whole group if it does not finish."""
        if self.alive():
            os.kill(self.pid, signal.SIGTERM)
            try:
                return self.proc.wait(60)
            except subprocess.TimeoutExpired:
                pass
        self.kill()
        return self.proc.returncode

    def kill(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(10)

    def close(self) -> None:
        if self.alive():
            self.kill()
        self.log_file.close()
        print(f"::group::Worker log: {self.name}", flush=True)
        print(self.log(), flush=True)
        print("::endgroup::", flush=True)


def broker() -> redis.Redis:
    return redis.Redis.from_url(BROKER_URL, socket_timeout=5, socket_connect_timeout=5)


def wait_for_broker(timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if broker().ping():
                return
        except redis.RedisError:
            pass
        time.sleep(1)
    raise ScenarioFailed("Redis did not come back")


def send(*durations: float) -> None:
    from config.celery import app

    for seconds in durations:
        app.send_task("watchdog_ci.nap", args=[seconds], queue=QUEUE)


def queued() -> int:
    return int(broker().llen(QUEUE))


def established_broker_ports(pid: int) -> list[int]:
    """Local ports of the TCP connections ``pid`` holds to Redis on 6379."""
    out = subprocess.run(
        ["ss", "-tnpH", "state", "established", "( dport = :6379 )"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    ports = []
    for line in out.splitlines():
        if f"pid={pid}," not in line:
            continue
        match = re.search(r"\S+:(\d+)\s+\S+:6379\s", line)
        if match:
            ports.append(int(match.group(1)))
    return sorted(set(ports))


class Blackhole:
    """Drop every packet of the given local ports, both ways (no RST: half-open)."""

    def __init__(self, ports: list[int]):
        self.rules = []
        for port in ports:
            self.rules.append(["OUTPUT", "-p", "tcp", "--sport", str(port), "-j", "DROP"])
            self.rules.append(["INPUT", "-p", "tcp", "--dport", str(port), "-j", "DROP"])

    def __enter__(self):
        for rule in self.rules:
            subprocess.run(["sudo", "iptables", "-I", *rule], check=True)  # noqa: S603, S607
        return self

    def __exit__(self, *exc):
        for rule in self.rules:
            subprocess.run(["sudo", "iptables", "-D", *rule], check=False)  # noqa: S603, S607


def gone(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return stat.rsplit(")", 1)[-1].split()[0] == "Z"


def flush_queue() -> None:
    broker().delete(QUEUE, "unacked", "unacked_index")


# --- scenarios ------------------------------------------------------------------------------


def scenario_idle() -> None:
    worker = Worker("idle")
    try:
        worker.wait_ready()
        check(worker.wait_for_log(WATCHDOG_STARTED, 10), "idle: the watchdog did not start")
        time.sleep(30)  # 2.5 x the stall threshold with nothing to do
        check(worker.alive(), "idle: the worker ended")
        check(STALL_LINE not in worker.log(), "idle: the watchdog fired on an idle queue")
        code = worker.stop()
        check(code == 0, f"idle: warm shutdown exit code {code}, expected 0")
    finally:
        worker.close()


def scenario_busy() -> None:
    worker = Worker("busy")
    try:
        worker.wait_ready()
        check(worker.wait_for_log(WATCHDOG_STARTED, 10), "busy: the watchdog did not start")
        send(30, 30)  # both pool processes busy for 30 s
        time.sleep(2)
        send(0.1, 0.1, 0.1, 0.1)  # waits in the queue meanwhile
        time.sleep(3)
        check(queued() > 0, "busy: expected work waiting while the pool is busy")
        time.sleep(25)  # 28 s waiting, nothing received: past the 12 s threshold
        check(worker.alive(), "busy: the worker ended while its tasks were inside their limits")
        check(worker.wait_for_log("succeeded in", 40, count=6), "busy: not every task ran")
        check(STALL_LINE not in worker.log(), "busy: the watchdog fired on a busy pool")
        check(worker.alive(), "busy: the worker ended")
    finally:
        worker.close()


def scenario_broker_down() -> None:
    check(bool(REDIS_CONTAINER), "broker-down: WATCHDOG_CI_REDIS_CONTAINER is not set")
    worker = Worker("broker-down")
    try:
        worker.wait_ready()
        time.sleep(5)
        subprocess.run(["docker", "stop", REDIS_CONTAINER], check=True)  # noqa: S603, S607
        try:
            time.sleep(30)  # 2.5 x the stall threshold without a broker
            check(worker.alive(), "broker-down: the worker ended while the broker was down")
            check(STALL_LINE not in worker.log(), "broker-down: the watchdog fired")
            check("broker does not answer" in worker.log(), "broker-down: no watchdog warning")
        finally:
            subprocess.run(["docker", "start", REDIS_CONTAINER], check=True)  # noqa: S603, S607
            wait_for_broker()
        # After the outage either the worker consumes again or, if it can't, the watchdog
        # restarts it. Both are fine here; report which one happened.
        flush_queue()
        send(0.1)
        if worker.wait_for_log("succeeded in", 60):
            notice("Worker watchdog", "broker-down: the worker consumed again after the outage")
        elif not worker.alive():
            notice(
                "Worker watchdog",
                f"broker-down: after the outage the worker ended "
                f"(exit {worker.proc.returncode}) and would be restarted",
            )
        else:
            notice("Worker watchdog", "broker-down: no task ran within 60 s after the outage")
    finally:
        worker.close()


def main_thread_stack(log: str) -> str:
    """The MainThread block of the watchdog's stack dump."""
    after = log.split('Thread "MainThread"', 1)
    if len(after) < 2:
        return ""
    return after[1].split('\nThread "', 1)[0]


def blackhole_stall(name: str, *, env: dict[str, str] | None = None, running: float = 0) -> None:
    """Blackhole the worker's broker connections with work queued; expect the watchdog exit.

    ``running``: start a task of that many seconds first, so it finishes (and its acks_late ack
    is sent) on the dead connection.
    """
    worker = Worker(name, env=env)
    try:
        worker.wait_ready()
        check(worker.wait_for_log(WATCHDOG_STARTED, 10), f"{name}: the watchdog did not start")
        time.sleep(5)  # past the startup grace; connections settled
        children = worker.children()
        check(len(children) >= 2, f"{name}: expected 2 pool processes, found {sorted(children)}")
        if running:
            send(running)
            check(worker.wait_for_log("watchdog_ci.nap[", 15), f"{name}: the task never arrived")
            time.sleep(0.5)  # the child has started it
        ports = established_broker_ports(worker.pid)
        check(bool(ports), f"{name}: no broker connection of the worker found")
        print(f"{name}: blackholing the worker's broker connections {ports}", flush=True)
        with Blackhole(ports):
            sent_at = time.monotonic()
            send(0.1, 0.1, 0.1)
            try:
                code = worker.proc.wait(90)
            except subprocess.TimeoutExpired:
                code = None
            took = time.monotonic() - sent_at
        check(code == EXIT_CODE, f"{name}: exit code {code}, expected {EXIT_CODE}")
        log = worker.log()
        check(STALL_LINE in log, f"{name}: the watchdog line is missing")
        check('Thread "MainThread"' in log, f"{name}: the thread stacks are missing")
        check(took >= 12, f"{name}: ended after {took:.0f}s, before the 12 s threshold")
        # Celery's prefork children also get PR_SET_PDEATHSIG(SIGKILL) (celery/concurrency/
        # prefork.py), so they would die with the main process anyway; this check can't tell
        # the watchdog's own SIGKILL from that. The unit tests cover the watchdog's kill path.
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(gone(pid) for pid in children):
            time.sleep(0.5)
        left = sorted(pid for pid in children if not gone(pid))
        check(not left, f"{name}: pool processes still running after the exit: {left}")
        check("redis://" not in log.split(STALL_LINE, 1)[1], f"{name}: a broker URL was logged")
        main = main_thread_stack(log.split(STALL_LINE, 1)[1])
        blocked = any(mark in main for mark in ("recv", "_read_from_socket", "read_response"))
        notice(
            "Worker watchdog",
            f"{name}: worker ended {took:.0f}s after work was queued; main thread "
            + ("blocked in a socket read" if blocked else "not in a socket read"),
        )
    finally:
        worker.close()
        flush_queue()


def scenario_stall() -> None:
    blackhole_stall("stall")


def scenario_stall_blocked() -> None:
    # The incident's shape: production's old broker options (no socket timeout) and a task that
    # finishes on the dead connection, so the acks_late ack blocks the main thread in a read.
    blackhole_stall("stall-blocked", env={"WATCHDOG_CI_BROKER_OPTIONS": "prod-before"}, running=3)


def halfopen(name: str, label: str, *, limit: float, env: dict[str, str] | None = None) -> None:
    """Report only: does the worker get over a half-open broker connection by itself?"""
    import celery
    import kombu

    versions = f"celery {celery.__version__}, kombu {kombu.__version__}, redis {redis.__version__}"
    worker = Worker(name, watchdog=False, env=env)
    try:
        worker.wait_ready()
        time.sleep(5)
        ports = established_broker_ports(worker.pid)
        with Blackhole(ports):
            sent_at = time.monotonic()
            send(0.1)
            recovered = worker.wait_for_log("succeeded in", limit)
            took = time.monotonic() - sent_at
        if recovered:
            notice(
                "Half-open broker connection",
                f"{label}, {versions}: the worker recovered by itself after {took:.0f}s",
            )
        else:
            notice(
                "Half-open broker connection",
                f"{label}, {versions}: no recovery within {limit:.0f}s (alive: {worker.alive()})",
            )
            if worker.alive():
                # Where is it stuck? Celery prints every thread's stack on SIGUSR1.
                os.kill(worker.pid, signal.SIGUSR1)
                time.sleep(2)
    finally:
        worker.close()
        flush_queue()


def scenario_halfopen_baseline() -> None:
    halfopen(
        "halfopen-baseline",
        "baseline (prod before this branch)",
        limit=300,
        env={"WATCHDOG_CI_BROKER_OPTIONS": "prod-before"},
    )


def scenario_halfopen() -> None:
    halfopen("halfopen", "with the new broker options", limit=150)


SCENARIOS = {
    "idle": scenario_idle,
    "busy": scenario_busy,
    "broker-down": scenario_broker_down,
    "stall": scenario_stall,
    "stall-blocked": scenario_stall_blocked,
    "halfopen-baseline": scenario_halfopen_baseline,
    "halfopen": scenario_halfopen,
}


def main(names: list[str]) -> int:
    wait_for_broker()
    failed = []
    for name in names or list(SCENARIOS):
        flush_queue()
        print(f"=== scenario {name}", flush=True)
        started = time.monotonic()
        try:
            SCENARIOS[name]()
        except ScenarioFailed as exc:
            print(f"::error title=Worker watchdog {name}::{exc}", flush=True)
            failed.append(name)
        print(
            f"=== scenario {name}: {'FAILED' if name in failed else 'ok'} "
            f"in {time.monotonic() - started:.0f}s",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
