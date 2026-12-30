import socket
import sys

import pytest
import redis
from django.conf import settings
from kombu.transport import redis as kombu_redis

from common.redis_tls import tcp_keepalive_options

OPTIONS = settings.CELERY_BROKER_TRANSPORT_OPTIONS


def test_every_broker_option_is_one_kombu_reads():
    # A misspelt key would be ignored silently by kombu.
    known = set(kombu_redis.Channel.from_transport_options)
    assert set(OPTIONS) <= known, set(OPTIONS) - known


def test_broker_options_bound_reads_and_detect_dead_connections():
    assert OPTIONS["visibility_timeout"] == 3600
    assert OPTIONS["visibility_timeout"] > settings.CELERY_TASK_TIME_LIMIT
    assert OPTIONS["socket_connect_timeout"] == 10
    assert OPTIONS["socket_timeout"] == 30
    # Longer than kombu's 1 s server-side BRPOP timeout, so an idle queue never times out.
    assert OPTIONS["socket_timeout"] > kombu_redis.Transport.brpop_timeout
    assert OPTIONS["socket_keepalive"] is True
    assert OPTIONS["socket_keepalive_options"] == tcp_keepalive_options()
    assert OPTIONS["health_check_interval"] == 25
    assert not OPTIONS.get("retry_on_timeout")


def test_redis_py_accepts_the_options_for_plain_and_tls_connections():
    kwargs = {
        key: OPTIONS[key]
        for key in (
            "socket_timeout",
            "socket_connect_timeout",
            "socket_keepalive",
            "socket_keepalive_options",
            "health_check_interval",
        )
    }
    plain = redis.Connection(host="broker.invalid", **kwargs)
    tls = redis.SSLConnection(host="broker.invalid", ssl_cert_reqs="required", **kwargs)

    for connection in (plain, tls):
        assert connection.socket_timeout == 30
        assert connection.socket_keepalive is True
        assert connection.socket_keepalive_options == OPTIONS["socket_keepalive_options"]


def test_keepalive_options_are_valid_socket_options():
    options = tcp_keepalive_options(idle=60, interval=10, count=3)
    assert options  # every supported platform has at least TCP_KEEPIDLE
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for option, value in options.items():
            sock.setsockopt(socket.IPPROTO_TCP, option, value)  # raises if the kernel refuses


@pytest.mark.skipif(sys.platform != "linux", reason="Linux socket options")
def test_keepalive_options_on_linux():
    assert tcp_keepalive_options(idle=60, interval=10, count=3) == {
        socket.TCP_KEEPIDLE: 60,
        socket.TCP_KEEPINTVL: 10,
        socket.TCP_KEEPCNT: 3,
        socket.TCP_USER_TIMEOUT: 90_000,
    }
