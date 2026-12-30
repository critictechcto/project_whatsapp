"""TLS options for Redis clients built from ``REDIS_URL``-style URLs.

Managed Redis/Valkey only accepts TLS (``rediss://``). redis-py verifies certificates by default,
but kombu (the Celery broker) silently falls back to ``CERT_NONE`` unless ``broker_use_ssl`` is
set, so settings build every client's options from here to get the same verified TLS everywhere.

It also holds the TCP keepalive options for long-lived Redis connections (the Celery broker).

Import-light on purpose: ``config.settings`` imports it before Django is configured.
"""

import socket
import ssl
from urllib.parse import urlsplit

CERT_REQS = {
    "required": ssl.CERT_REQUIRED,
    "optional": ssl.CERT_OPTIONAL,
    "none": ssl.CERT_NONE,
}


def is_tls_url(url: str) -> bool:
    return urlsplit(url or "").scheme == "rediss"


def redis_ssl_options(url: str, *, cert_reqs: str = "required", ca_certs: str = "") -> dict:
    """redis-py/kombu keyword arguments for ``url``: empty for ``redis://``, TLS for ``rediss://``.

    ``cert_reqs`` is ``required`` (default), ``optional`` or ``none``; ``ca_certs`` is an optional
    CA bundle path (empty = the system trust store).
    """
    if not is_tls_url(url):
        return {}
    try:
        verify_mode = CERT_REQS[(cert_reqs or "required").strip().lower()]
    except KeyError:
        raise ValueError(
            f"Invalid Redis TLS certificate requirement {cert_reqs!r}; "
            f"use one of {', '.join(CERT_REQS)}."
        ) from None
    options: dict = {"ssl_cert_reqs": verify_mode}
    if ca_certs:
        options["ssl_ca_certs"] = ca_certs
    return options


def tcp_keepalive_options(*, idle: int = 60, interval: int = 10, count: int = 3) -> dict[int, int]:
    """redis-py ``socket_keepalive_options``: notice a dead peer in ``idle + interval * count`` s.

    redis-py sets these on the TCP socket before the TLS handshake, so they work for ``rediss://``.
    Without them ``socket_keepalive`` waits the kernel's 2 hours before the first probe.
    ``TCP_USER_TIMEOUT`` (Linux) bounds the same detection when data is in flight unacknowledged,
    for example a command written into a connection whose path silently died, where keepalive
    probes are not sent. Options the platform lacks are left out (Windows or macOS dev machines).
    """
    wanted = {
        "TCP_KEEPIDLE": idle,
        "TCP_KEEPINTVL": interval,
        "TCP_KEEPCNT": count,
        "TCP_USER_TIMEOUT": (idle + interval * count) * 1000,  # milliseconds
    }
    return {getattr(socket, name): value for name, value in wanted.items() if hasattr(socket, name)}
