import logging

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings as django_settings

from common import tasks
from common.tasks import send_heartbeat

SECRET_URL = "https://uptime.example.com/api/v1/heartbeat/plantedtoken?key=plantedkey"


@pytest.fixture
def monitor(monkeypatch, settings):
    """Answers the pings. ``reply`` is a response or an exception."""

    class Monitor:
        reply: object = httpx.Response(200)
        requests: list[httpx.Request] = []

        def handle(self, request):
            self.requests.append(request)
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    fake = Monitor()
    fake.requests = []
    settings.HEARTBEAT_URL = SECRET_URL
    monkeypatch.setattr(tasks, "_transport", httpx.MockTransport(fake.handle))
    return fake


def test_pings_the_monitor(monitor, caplog):
    with caplog.at_level(logging.INFO):
        result = send_heartbeat.delay()

    (request,) = monitor.requests
    assert request.method == "GET"
    assert str(request.url) == SECRET_URL
    assert result.get() is None
    assert "planted" not in caplog.text


def test_off_when_unset(monitor, settings, caplog):
    settings.HEARTBEAT_URL = ""
    send_heartbeat()

    assert monitor.requests == []
    assert not caplog.records


@pytest.mark.parametrize("url", ["http://uptime.example.com/planted", "planted", "file:///planted"])
def test_only_https(monitor, settings, url, caplog):
    settings.HEARTBEAT_URL = url
    send_heartbeat()

    assert monitor.requests == []
    assert "must start with https://" in caplog.text
    assert "planted" not in caplog.text


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(302, headers={"Location": "https://elsewhere.example/planted"}),
        httpx.Response(404),
        httpx.Response(500),
        httpx.ConnectTimeout("planted"),
        httpx.ConnectError("planted"),
        httpx.InvalidURL("planted"),
        SoftTimeLimitExceeded("planted"),
        RuntimeError("planted"),
    ],
)
def test_failures_are_logged_without_the_url_and_never_raise(monitor, reply, caplog):
    monitor.reply = reply
    result = send_heartbeat.apply(throw=False)

    assert result.successful()
    assert result.result is None
    assert len(monitor.requests) == 1  # no redirect followed
    (record,) = [r for r in caplog.records if r.name == "common.tasks"]
    assert record.levelno == logging.WARNING
    assert "planted" not in caplog.text
    assert not record.exc_info


def test_http_client_logs_stay_off():
    # httpx logs every request URL at INFO.
    for name in ("httpx", "httpcore"):
        assert django_settings.LOGGING["loggers"][name]["level"] == "WARNING"
