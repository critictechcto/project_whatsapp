"""The caller's real IP address for the developer API's limits and logs.

App Platform's ingress sets ``do-connecting-ip`` (production ``CLIENT_IP_HEADER``). DRF's
``get_ident`` and ``REMOTE_ADDR`` under daphne ``--proxy-headers`` come from the first
``X-Forwarded-For`` entry, which a client can fake, so ``X-Forwarded-For`` is never read here.
docs/contracts/developer-api.md, "Request log".
"""

import ipaddress

from django.conf import settings

UNKNOWN = ""


def _valid(value) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 45:
        return UNKNOWN
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return UNKNOWN


def client_ip(request) -> str:
    """The address from ``CLIENT_IP_HEADER`` when set and valid, else ``REMOTE_ADDR`` when
    valid, else ``""`` (unknown). Works with a Django or a DRF request."""
    meta = getattr(request, "META", {}) or {}
    header = (getattr(settings, "CLIENT_IP_HEADER", "") or "").strip()
    if header:
        found = _valid(meta.get("HTTP_" + header.upper().replace("-", "_")))
        if found:
            return found
    return _valid(meta.get("REMOTE_ADDR"))
