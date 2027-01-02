"""The caller's IP address for the developer API's limits and logs.

Only the platform's connecting-IP header is trusted in production (``CLIENT_IP_HEADER``, App
Platform's ``do-connecting-ip``); otherwise the address is unknown (``""``). The header must hold
exactly one IPv4 or IPv6 address: a missing, malformed or repeated value (Django joins repeated
headers with a comma) is unknown, and no other source is used instead. Without a configured
header (development and tests) the connection's ``REMOTE_ADDR`` is used.
docs/contracts/developer-api.md, "Request log".
"""

import ipaddress

from django.conf import settings

UNKNOWN = ""
MAX_LENGTH = 45  # the longest IPv6 text form, and the model fields' max_length


def single_address(value) -> str:
    """``value`` as one normalised IP address, or ``""`` when it is anything else."""
    text = str(value or "").strip()
    if not text or len(text) > MAX_LENGTH or "," in text or "%" in text:
        return UNKNOWN
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return UNKNOWN


def client_ip(request) -> str:
    """The address from ``CLIENT_IP_HEADER`` when that is configured (else unknown), or
    ``REMOTE_ADDR`` when no header is configured. Works with a Django or a DRF request."""
    meta = getattr(request, "META", {}) or {}
    header = (getattr(settings, "CLIENT_IP_HEADER", "") or "").strip()
    if header:
        return single_address(meta.get("HTTP_" + header.upper().replace("-", "_")))
    return single_address(meta.get("REMOTE_ADDR"))
