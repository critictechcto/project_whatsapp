"""Waiting after Meta's 130429 ("Cloud API message throughput has been reached").

Meta refuses the request without accepting the message, so sending it again can never deliver
it twice. ``inbox.dispatch_message`` therefore puts the message back to ``queued`` with a
``models.SendWait`` row and tries again after a growing, jittered wait, until the message's
limit (:func:`retry_limit`, counted from the first 130429) has passed; then it fails with
130429. Nothing else is retried this way: network errors after the request was sent, timeouts
and responses without a message id stay ``network_unknown``/``invalid_response`` because Meta
may have accepted the message.
"""

import random
from datetime import timedelta

from apps.message_templates.models import MessageTemplate
from apps.whatsapp.client.errors import GraphAPIError, NetworkError

from .models import Message

SPEED_LIMIT_CODE = 130429
WAITING_ERROR_CODE = str(SPEED_LIMIT_CODE)
WAITING_TEXT = "Waiting: Meta's speed limit. UpChatz will try again shortly."

# The first wait is 2-4 s; each attempt doubles it, up to 2.5-5 minutes. With jitter ("equal
# jitter": half fixed, half random) messages that hit the limit together spread out.
BACKOFF_BASE_SECONDS = 4.0
BACKOFF_CAP_SECONDS = 300.0

# How long after the first 130429 a message may still be sent, by kind (see retry_limit).
CAMPAIGN_LIMIT = timedelta(hours=1)
API_LIMIT = timedelta(hours=1)
ORDER_UPDATE_LIMIT = timedelta(minutes=30)
BOT_LIMIT = timedelta(minutes=10)
AUTOMATION_LIMIT = timedelta(minutes=10)
INBOX_REPLY_LIMIT = timedelta(minutes=5)
AUTHENTICATION_LIMIT = timedelta(minutes=5)
DEFAULT_LIMIT = timedelta(hours=1)

# While a retry check holds a message (its campaign is paused), it is checked again after this,
# growing to HOLD_RECHECK_MAX_SECONDS for long holds, with jitter: 1,000 held messages cost about
# 3 dispatch runs a second.
HOLD_RECHECK_SECONDS = 60.0
HOLD_RECHECK_MAX_SECONDS = 300.0
# A retry that starts this long after the deadline (the workers were down) is too late to send:
# the message fails with 130429 without calling Meta.
TOO_LATE_AFTER = timedelta(minutes=2)
TOO_LATE_TEXT = (
    "Not sent in time: UpChatz couldn't try again before this message's time ran out, for "
    "example during a restart."
)


def is_refused_for_speed(exc: GraphAPIError) -> bool:
    """Meta refused the request because of the number's throughput, so nothing went out:
    130429, or an HTTP 429 without a Meta error code. Never a network error (the request may
    have reached Meta) and never another code: 131056 (pair rate limit), 80007, 4, 17, 32 and
    613 keep their old handling (``tasks._retry_or_fail``)."""
    if isinstance(exc, NetworkError):
        return False
    return exc.code == SPEED_LIMIT_CODE or (exc.code is None and exc.http_status == 429)


def backoff_seconds(attempt: int, *, retry_after: float | None = None, rng=random) -> float:
    """The wait before attempt ``attempt + 1`` (``attempt`` >= 1 is the number of 130429s so
    far): between half and all of ``min(cap, base * 2**(attempt - 1))``. Meta's Retry-After,
    when it sends one, is a lower bound and may be longer than the cap (the caller keeps the
    wait within the deadline; waits beyond a countdown are dispatched by the sweep)."""
    ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** max(0, attempt - 1))
    wait = rng.uniform(ceiling / 2, ceiling)
    if retry_after:
        wait = max(wait, float(retry_after))
    return wait


def retry_limit(message: Message) -> timedelta:
    """How long after its first 130429 ``message`` may still be sent.

    - One-time passwords (AUTHENTICATION templates), from any source: 5 minutes; a code that
      arrives later has usually expired.
    - Inbox replies written by an agent: 5 minutes. The agent is watching the chat; after that
      it fails and they can send it again rather than have it land long after the conversation.
    - Automation replies and the shop bot (menus, cart, checkout steps): 10 minutes. The
      customer just wrote; a bot answer much later no longer fits the chat.
    - Order updates and payment links (``order_placed_at`` set; a payment link is sent once the
      order is pending payment, which sets ``placed_at``): 30 minutes. Still useful a little
      late, but not an hour after the buyer asked. The link itself expires after
      ``PAYMENT_LINK_EXPIRY_MINUTES`` (30 by default), so one sent late has less time left.
    - Campaigns and developer API sends: 1 hour. Bulk sends where late is better than missing.
    """
    if (
        message.type == Message.Type.TEMPLATE
        and message.template_category == MessageTemplate.Category.AUTHENTICATION
    ):
        return AUTHENTICATION_LIMIT
    source = message.source
    if source == Message.Source.CAMPAIGN:
        return CAMPAIGN_LIMIT
    if source == Message.Source.API:
        return API_LIMIT
    if source == Message.Source.INBOX:
        return INBOX_REPLY_LIMIT
    if source == Message.Source.AUTOMATION:
        return AUTOMATION_LIMIT
    if source == Message.Source.COMMERCE:
        return ORDER_UPDATE_LIMIT if message.order_placed_at is not None else BOT_LIMIT
    return DEFAULT_LIMIT


def limit_pauses_while_held(message: Message) -> bool:
    """Whether the time a retry check holds ``message`` (its campaign paused) is left out of its
    limit. Not for one-time passwords and inbox replies: their limits are wall-clock time from
    the first 130429, so a pause or hold never makes them go out late."""
    if (
        message.type == Message.Type.TEMPLATE
        and message.template_category == MessageTemplate.Category.AUTHENTICATION
    ):
        return False
    return message.source != Message.Source.INBOX


def hold_recheck_seconds(held_for: timedelta, *, rng=random) -> float:
    """When to check a held message again: every minute for the first 10 minutes of the hold,
    then every 5 minutes, each with up to 20% jitter."""
    base = HOLD_RECHECK_SECONDS if held_for < timedelta(minutes=10) else HOLD_RECHECK_MAX_SECONDS
    return rng.uniform(base * 0.8, base)
