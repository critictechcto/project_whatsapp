"""Accounts that must confirm their email first (``EMAIL_VERIFICATION_REQUIRED_FROM``).

Connecting a WhatsApp number, sending a campaign and inviting people call
:func:`require_verified_email` in their API views. Services, tasks and receivers never do, so work
that is already scheduled or running doesn't depend on the person who started it.
"""

import logging
from datetime import datetime
from functools import lru_cache

from django.conf import settings
from django.utils import timezone

from .exceptions import EmailNotVerified

logger = logging.getLogger(__name__)


@lru_cache(maxsize=8)
def _parse(raw: str) -> datetime | None:
    """Cached, so each process logs the outcome once. The value itself is only logged when valid."""
    try:
        moment = datetime.fromisoformat(raw)
        if timezone.is_naive(moment):
            moment = timezone.make_aware(moment, timezone.get_default_timezone())
    except (ValueError, OverflowError):
        logger.warning(
            "Email verification is not enforced: EMAIL_VERIFICATION_REQUIRED_FROM is not an ISO "
            "date or datetime such as 2027-01-15. See docs/deployment/app-platform.md."
        )
        return None
    logger.info(
        "Email verification is required for accounts created from %s.", moment.isoformat(" ")
    )
    return moment


def required_from() -> datetime | None:
    """Accounts created at or after this moment must verify; None while the rule is off.

    A value without a timezone is India time (``TIME_ZONE``), and a date alone is its midnight.
    Never raises: an invalid value leaves the rule off.
    """
    raw = settings.EMAIL_VERIFICATION_REQUIRED_FROM.strip()
    return _parse(raw) if raw else None


def must_verify_email(user) -> bool:
    if user.email_verified_at is not None:
        return False
    cutoff = required_from()
    return cutoff is not None and user.date_joined >= cutoff


def require_verified_email(user) -> None:
    """Raise 403 ``email_not_verified`` when ``user`` must confirm their email first."""
    if must_verify_email(user):
        raise EmailNotVerified()
