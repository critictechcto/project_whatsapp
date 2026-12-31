"""Meta's messaging limit tiers: reading them safely from the Graph API and webhooks.

Under Meta's current rules the messaging limit is the number of unique customers a business
portfolio can deliver messages to outside a customer service window in a moving 24 hours
(250, 2,000, 10,000, 100,000 or unlimited), shared by every number of the portfolio. Meta has no
API for how much of it is used; ``apps.whatsapp.usage`` estimates that.
"""

import re
from typing import Any

# Requested on phone numbers; ``messaging_limit_tier`` is its deprecated predecessor.
LIMIT_FIELD = "whatsapp_business_manager_messaging_limit"
LEGACY_LIMIT_FIELD = "messaging_limit_tier"

TIER_RE = re.compile(r"^TIER_[A-Z0-9_]+$")
TIER_MAX_LENGTH = 32
UNLIMITED = "TIER_UNLIMITED"
NOT_SET = "TIER_NOT_SET"
_AMOUNT_RE = re.compile(r"^TIER_(\d+)(K|M)?$")
_SUFFIX = {None: 1, "K": 1_000, "M": 1_000_000}

STATE_KNOWN = "known"
STATE_UNLIMITED = "unlimited"
STATE_UNKNOWN = "unknown"


def normalise_tier(value: Any) -> str:
    """A tier string such as ``TIER_2K``, or "" when the value is blank, ``TIER_NOT_SET`` or not
    a tier at all. Never raises: a strange value from Meta must not break connecting or syncing."""
    if not isinstance(value, str):
        return ""
    tier = value.strip().upper()
    if len(tier) > TIER_MAX_LENGTH or not TIER_RE.match(tier) or tier == NOT_SET:
        return ""
    return tier


def tier_from_phone_data(data: dict) -> str | None:
    """The tier from a phone number object: the new field first, the deprecated one as a
    fallback. None when the object has neither key (leave the stored tier alone)."""
    if LIMIT_FIELD not in data and LEGACY_LIMIT_FIELD not in data:
        return None
    return normalise_tier(data.get(LIMIT_FIELD)) or normalise_tier(data.get(LEGACY_LIMIT_FIELD))


def tier_from_limit_value(value: Any) -> str:
    """``max_daily_conversations_per_business`` as a tier. Meta documents tier strings
    (``TIER_2K``), its example sends integers (``2000``) and its limits changes page lists
    ``UNLIMITED``; ``-1`` is unlimited in the deprecated ``max_daily_conversation_per_phone``."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        value = int(value.strip())
    # Meta's "upcoming messaging limits changes" page lists 2000, 10000, 100000 and UNLIMITED.
    if isinstance(value, str) and value.strip().upper() == "UNLIMITED":
        return UNLIMITED
    if isinstance(value, int):
        if value == -1:
            return UNLIMITED
        if value <= 0:
            return ""
        if value % 1_000 == 0:
            return normalise_tier(f"TIER_{value // 1_000}K")
        return normalise_tier(f"TIER_{value}")
    return normalise_tier(value)


def tier_state(tier: str) -> tuple[str, int | None]:
    """``(limit_state, limit)``: ``("known", 250)``, ``("unlimited", None)`` or
    ``("unknown", None)``."""
    tier = normalise_tier(tier)
    if tier == UNLIMITED:
        return STATE_UNLIMITED, None
    match = _AMOUNT_RE.match(tier)
    if not match:
        return STATE_UNKNOWN, None
    amount = int(match.group(1)) * _SUFFIX[match.group(2)]
    return (STATE_KNOWN, amount) if amount > 0 else (STATE_UNKNOWN, None)
