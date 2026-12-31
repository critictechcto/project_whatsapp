"""Estimated use of Meta's messaging limit, per business portfolio of a workspace.

Under Meta's current rules the limit counts unique customers a business portfolio delivers
messages to outside a customer service window, in a moving 24 hours, shared by every number of
the portfolio. Meta has no API for how much is used, so we count our own messages
(``docs/contracts/messaging-limits.md``):

- a customer counts once when, in the last 24 hours, one of the portfolio's numbers in this
  workspace sent them a template message that Meta accepted (it has a wamid) and that hasn't
  failed, and they hadn't written to that number in the 24 hours before that send (so the
  service window was most likely closed);
- the room a customer takes comes back 24 hours after their latest counted message.

Only the request workspace's messages are counted, even when another workspace (or another tool)
uses the same portfolio, and nothing about other workspaces is returned.
"""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.db.models import DateTimeField, Exists, ExpressionWrapper, Max, OuterRef
from django.utils import timezone

from apps.inbox.models import Message

from . import limits
from .models import PhoneNumber, WhatsAppBusinessAccount

WINDOW = timedelta(hours=24)
# Whole hours from now until a customer's 24 hours end (0-23); parameters: WINDOW, now.
HOUR_FROM_NOW_SQL = (
    "LEAST(GREATEST(FLOOR(EXTRACT(EPOCH FROM (t.last_sent + %s - %s)) / 3600), 0), 23)::integer"
)
CACHE_SECONDS = 60
NEARLY_USED_RATIO = 0.8

LEVEL_OK = "ok"
LEVEL_NEARLY_USED = "nearly_used"
LEVEL_USED_UP = "used_up"
LEVEL_UNLIMITED = "unlimited"
LEVEL_UNKNOWN = "unknown"


def cache_key(workspace_id) -> str:
    return f"whatsapp:messaging-limits:{workspace_id}"


def forget(workspace_id) -> None:
    cache.delete(cache_key(workspace_id))


def portfolio_key(waba: WhatsAppBusinessAccount) -> str:
    """The business portfolio id, or ``waba:<pk>`` for an account whose portfolio is unknown."""
    return waba.business_id or f"waba:{waba.pk}"


def is_connected(phone: PhoneNumber) -> bool:
    return (
        phone.waba.status != WhatsAppBusinessAccount.Status.DISCONNECTED
        and phone.registration_status != PhoneNumber.RegistrationStatus.DEREGISTERED
    )


def messaging_limits(workspace, *, now: datetime | None = None) -> dict[str, Any]:
    """``{"generated_at", "portfolios": [...]}``, cached for :data:`CACHE_SECONDS` per workspace.
    An empty list means the workspace has no connected number."""
    key = cache_key(workspace.pk)
    if now is None and (cached := cache.get(key)) is not None:
        return cached
    report = build_report(workspace, now=now or timezone.now())
    if now is None:
        cache.set(key, report, timeout=CACHE_SECONDS)
    return report


def build_report(workspace, *, now: datetime) -> dict[str, Any]:
    phones = list(
        PhoneNumber.objects.filter(workspace=workspace)
        .select_related("waba")
        .order_by("-is_default", "display_phone_number", "pk")
    )
    groups: dict[str, list[PhoneNumber]] = defaultdict(list)
    for phone in phones:
        groups[portfolio_key(phone.waba)].append(phone)
    portfolios = []
    for key, members in groups.items():
        connected = [phone for phone in members if is_connected(phone)]
        if connected:
            portfolios.append(_portfolio(workspace, key, members, connected, now))
    return {"generated_at": now, "portfolios": portfolios}


def _read_at(phone: PhoneNumber) -> datetime | None:
    return phone.messaging_limit_updated_at or phone.last_synced_at


def _limit_tier(phones: list[PhoneNumber]) -> tuple[str, datetime | None]:
    """The tier most recently read from Meta among the portfolio's numbers, and when."""
    known = [phone for phone in phones if limits.normalise_tier(phone.messaging_limit_tier)]
    candidates = known or phones
    dated = [phone for phone in candidates if _read_at(phone) is not None]
    latest = max(dated, key=_read_at) if dated else candidates[0]
    tier = limits.normalise_tier(latest.messaging_limit_tier) if known else ""
    return tier, _read_at(latest)


def _level(state: str, limit: int | None, used: int) -> str:
    if state == limits.STATE_UNLIMITED:
        return LEVEL_UNLIMITED
    if state != limits.STATE_KNOWN or not limit:
        return LEVEL_UNKNOWN
    if used >= limit:
        return LEVEL_USED_UP
    if used >= limit * NEARLY_USED_RATIO:
        return LEVEL_NEARLY_USED
    return LEVEL_OK


def _portfolio(workspace, key, members, connected, now) -> dict[str, Any]:
    tier, synced_at = _limit_tier(connected)
    state, limit = limits.tier_state(tier)
    used, frees_up, next_frees_up_at = count_used(workspace.pk, [p.pk for p in members], now)
    business_id = connected[0].waba.business_id or None
    return {
        "key": key,
        "business_id": business_id,
        "limit_tier": tier or None,
        "limit": limit,
        "limit_state": state,
        "used": used,
        "remaining": max(limit - used, 0) if limit is not None else None,
        "level": _level(state, limit, used),
        "limit_synced_at": synced_at,
        "next_frees_up_at": next_frees_up_at,
        "frees_up": frees_up,
        "numbers": [
            {
                "id": phone.pk,
                "display_phone_number": phone.display_phone_number,
                "verified_name": phone.verified_name,
            }
            for phone in connected
        ],
    }


def counted_messages(workspace_id, phone_pks, now: datetime):
    """Template messages that most likely used the limit: accepted by Meta, not failed, sent in
    the last 24 hours, with no message from the customer in the 24 hours before."""
    inbound_before = Message.objects.filter(
        conversation_id=OuterRef("conversation_id"),
        direction=Message.Direction.INBOUND,
        created_at__lt=OuterRef("sent_at"),
        created_at__gte=ExpressionWrapper(
            OuterRef("sent_at") - WINDOW, output_field=DateTimeField()
        ),
    )
    return (
        # These first conditions match the partial index ``inbox_msg_tmpl_sent_idx``.
        Message.objects.filter(
            workspace_id=workspace_id,
            direction=Message.Direction.OUTBOUND,
            type=Message.Type.TEMPLATE,
            wamid__isnull=False,
            sent_at__gte=now - WINDOW,
            sent_at__lte=now,
            conversation__phone_number_id__in=list(phone_pks),
        )
        .exclude(status=Message.Status.FAILED)
        .filter(~Exists(inbound_before))
    )


def count_used(workspace_id, phone_pks, now: datetime) -> tuple[int, list[dict], datetime | None]:
    """``(used, frees_up, next_frees_up_at)`` in one aggregate query.

    ``frees_up`` lists, per hour from now, how many customers' 24 hours end in that hour:
    ``[{"until": now + 1h, "count": 12}, ...]`` (hours with none are left out)."""
    per_contact = (
        counted_messages(workspace_id, phone_pks, now)
        .order_by()
        .values("conversation__contact_id")
        .annotate(last_sent=Max("sent_at"))
    )
    # The inner SQL is the ORM's own (values are parameters), wrapped to group by hour.
    inner_sql, inner_params = per_contact.query.sql_with_params()
    sql = (
        f"SELECT {HOUR_FROM_NOW_SQL}, COUNT(*), MIN(t.last_sent) "  # noqa: S608
        f"FROM ({inner_sql}) t GROUP BY 1 ORDER BY 1"
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [WINDOW, now, *inner_params])
        rows = cursor.fetchall()
    used = sum(count for _, count, _ in rows)
    frees_up = [
        {"until": now + timedelta(hours=hour + 1), "count": count} for hour, count, _ in rows
    ]
    earliest = min((first for _, _, first in rows), default=None)
    return used, frees_up, earliest + WINDOW if earliest is not None else None
