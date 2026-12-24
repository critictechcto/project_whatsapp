"""Plan entitlements: the one place other apps ask what a workspace's plan allows.

Signatures and keys are frozen by docs/contracts/wave-2.md. Unknown keys raise ``ValueError`` so
typos fail fast.

Semantics by subscription status (docs/contracts/billing-paid-trial.md, "Status semantics"):

| Status                     | Features | Limits                                  | Sending |
|----------------------------|----------|-----------------------------------------|---------|
| awaiting_payment           | none     | whatsapp_numbers = max(1, usage),       | blocked |
|                            |          | others = current usage                  |         |
| trialing, active, pending  | plan     | plan                                    | allowed |
| halted, cancelled, expired | none     | current usage                           | blocked |

- ``trialing``, ``active`` and ``pending``: the plan's limits and features (``pending`` covers
  an open checkout during the trial and Razorpay's payment-retry grace period).
- ``halted``, ``cancelled`` and ``expired``: access has ended (docs/contracts/billing-paid-trial.md,
  "When access ends"). A restricted baseline: every feature is off and each limit equals current
  usage, so existing data stays but nothing new can be added. ``can_send`` is False with
  ``send_block_reason`` ``plan_ended``: ``apps.inbox.sending`` refuses every message with
  ``PlanEnded`` (409 ``plan_ended``) except buyer updates for orders placed before access ended.
- ``awaiting_payment``: a new workspace that hasn't paid for the trial or a plan. The restricted
  baseline, except that one WhatsApp number may be connected, and ``can_send`` is False with
  ``send_block_reason`` ``trial_required``: ``apps.inbox.sending`` refuses every message with
  ``TrialRequired`` (409 ``trial_required``).

Limits are compared with live counts of the underlying rows (see ``services.usage_count``).
``record_usage`` writes an idempotent ledger; it doesn't change those counts.

The plan lookup is memoised on the workspace instance for a few seconds (no global cache), so a
request or task asking repeatedly costs one query; usage counts are always live.
"""

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from django.db import connection
from django.db.transaction import TransactionManagementError

from common.exceptions import Conflict

# Metrics with a per-plan limit (PlanLimits / UsageMetric keys).
WHATSAPP_NUMBERS = "whatsapp_numbers"
MEMBERS = "members"
CONTACTS = "contacts"
METRICS = (WHATSAPP_NUMBERS, MEMBERS, CONTACTS)

# Features a plan may include (Plan.features values).
CAMPAIGNS = "campaigns"  # creating, launching and resuming campaigns; Marketer and Complete
SCHEDULED_CAMPAIGNS = "scheduled_campaigns"
KEYWORD_AUTOMATIONS = "keyword_automations"
API_ACCESS = "api_access"
COMMERCE = "commerce"  # the WhatsApp store (catalog, carts, orders); Seller and Complete
ANALYTICS = "analytics"  # reports under /api/v1/analytics/; every current plan
# Chatbot flows (docs/contracts/flows.md): Complete and legacy Growth/Pro until the final plans
# are decided before launch.
CHATBOT_FLOWS = "chatbot_flows"
FEATURES = (
    CAMPAIGNS,
    SCHEDULED_CAMPAIGNS,
    KEYWORD_AUTOMATIONS,
    API_ACCESS,
    COMMERCE,
    ANALYTICS,
    CHATBOT_FLOWS,
)

ENTITLED_STATUSES = frozenset({"trialing", "active", "pending"})
RESTRICTED_STATUSES = frozenset({"halted", "cancelled", "expired"})
# Before the trial (or a plan) is paid: restricted, one number allowed, nothing can be sent.
AWAITING_PAYMENT = "awaiting_payment"
# Minimum limits while awaiting payment (the limit is never below current usage).
AWAITING_PAYMENT_FLOORS = {WHATSAPP_NUMBERS: 1}
# Access has really ended (``transitions.end_access``): nothing can be sent.
ACCESS_ENDED_STATUSES = RESTRICTED_STATUSES

# Why a workspace can't send (``send_block_reason``); None when it can.
TRIAL_REQUIRED = "trial_required"
PLAN_ENDED = "plan_ended"
SEND_BLOCK_REASONS = (TRIAL_REQUIRED, PLAN_ENDED)

MEMO_SECONDS = 5.0
_MEMO_ATTR = "_billing_entitlements"

_METRIC_LABELS = {
    WHATSAPP_NUMBERS: "WhatsApp numbers",
    MEMBERS: "team members",
    CONTACTS: "contacts",
}


class QuotaExceeded(Conflict):
    """409 ``quota_exceeded``. Raised with ``metric``/``limit``/``used``, the error envelope's
    ``details`` is ``{"metric", "limit", "used"}`` (numbers stay numbers)."""

    default_code = "quota_exceeded"
    default_detail = "Your plan's limit has been reached. Upgrade your plan to add more."

    def __init__(
        self,
        detail=None,
        code=None,
        *,
        metric: str | None = None,
        limit: int | None = None,
        used: int | None = None,
    ) -> None:
        self.metric, self.limit, self.used = metric, limit, used
        if metric is None:
            super().__init__(detail, code)
            return
        message = str(detail) if detail is not None else _quota_message(metric, limit, used)
        super().__init__(message, code)
        # common.exceptions builds the envelope from ``default_detail`` (message) and a dict
        # ``detail`` (details); set both on the instance so the details keep their int values.
        self.default_detail = message
        self.detail = {"metric": metric, "limit": limit, "used": used}

    def __str__(self) -> str:
        return str(self.default_detail) if self.metric is not None else super().__str__()

    def get_codes(self):
        return self.default_code if self.metric is not None else super().get_codes()

    def get_full_details(self):
        if self.metric is None:
            return super().get_full_details()
        return {"message": str(self.default_detail), "code": self.default_code}


def _quota_message(metric: str, limit: int | None, used: int | None) -> str:
    label = _METRIC_LABELS.get(metric, metric.replace("_", " "))
    return (
        f"Your plan allows {limit} {label} and this workspace has {used}. "
        "Upgrade your plan to add more."
    )


@dataclass(frozen=True, slots=True)
class Entitlements:
    status: str
    plan_slug: str
    restricted: bool
    limits: Mapping[str, int | None]
    features: frozenset[str]
    expires_at: float
    can_send: bool = True
    # ``trial_required`` | ``plan_ended`` | None (see :func:`send_block_reason`).
    send_block_reason: str | None = None
    # When access last ended (kept after a plan starts again); None if it never did.
    access_ended_at: datetime | None = None

    def baseline_limit(self, metric: str, used: int) -> int:
        """The limit while restricted: current usage, or the awaiting-payment floor if higher."""
        floor = AWAITING_PAYMENT_FLOORS.get(metric, 0) if self.status == AWAITING_PAYMENT else 0
        return max(used, floor)


def _check_metric(metric: str) -> None:
    if metric not in METRICS:
        raise ValueError(f"Unknown entitlement metric {metric!r}; expected one of {METRICS}.")


def _check_feature(feature: str) -> None:
    if feature not in FEATURES:
        raise ValueError(f"Unknown plan feature {feature!r}; expected one of {FEATURES}.")


def get_entitlements(workspace) -> Entitlements:
    """The workspace's plan limits and features for its current status (memoised briefly)."""
    memo = getattr(workspace, _MEMO_ATTR, None)
    if memo is not None and memo.expires_at > time.monotonic():
        return memo

    from . import services

    subscription = services.get_subscription(workspace)
    plan = subscription.plan
    restricted = subscription.status not in ENTITLED_STATUSES
    features = frozenset() if restricted else frozenset(f for f in plan.features if f in FEATURES)
    reason = block_reason_for(subscription.status)
    memo = Entitlements(
        status=subscription.status,
        plan_slug=plan.slug,
        restricted=restricted,
        limits={metric: plan.limit(metric) for metric in METRICS},
        features=features,
        expires_at=time.monotonic() + MEMO_SECONDS,
        can_send=reason is None,
        send_block_reason=reason,
        access_ended_at=subscription.access_ended_at,
    )
    setattr(workspace, _MEMO_ATTR, memo)
    return memo


def clear_cache(workspace) -> None:
    """Drop the memoised entitlements after the subscription changes."""
    workspace.__dict__.pop(_MEMO_ATTR, None)


def effective_limit(workspace, metric: str, used: int) -> int | None:
    """The limit that applies now: the plan's, or the baseline (``used``, or one WhatsApp number
    while awaiting payment) when the subscription is restricted."""
    _check_metric(metric)
    entitlements = get_entitlements(workspace)
    if entitlements.restricted:
        return entitlements.baseline_limit(metric, used)
    return entitlements.limits[metric]


def block_reason_for(status: str) -> str | None:
    """``trial_required`` while awaiting payment, ``plan_ended`` once access has ended (halted,
    cancelled, expired), None for the statuses that may send (trialing, active, pending)."""
    if status == AWAITING_PAYMENT:
        return TRIAL_REQUIRED
    if status in ACCESS_ENDED_STATUSES:
        return PLAN_ENDED
    return None


def can_send(workspace) -> bool:
    """Whether the workspace may send WhatsApp messages: False while awaiting payment and once
    access has ended (see :func:`send_block_reason`)."""
    return get_entitlements(workspace).can_send


def send_block_reason(workspace) -> str | None:
    """Why nothing can be sent: ``trial_required``, ``plan_ended`` or None (sending allowed)."""
    return get_entitlements(workspace).send_block_reason


@dataclass(frozen=True, slots=True)
class SendState:
    """The subscription fields the sending path checks, read fresh from the database."""

    status: str
    access_ended_at: datetime | None

    @property
    def block_reason(self) -> str | None:
        return block_reason_for(self.status)


def locked_send_state(workspace) -> SendState:
    """Read the workspace's status with a shared row lock (``FOR SHARE``), held until the
    surrounding transaction ends. Dispatch calls Meta while holding it: ending access updates
    the row, so it waits for sends already past this check, and every later check sees the
    ended status. Shared locks don't block each other, so sends never wait on one another.
    Must run inside ``transaction.atomic()``."""
    if not connection.in_atomic_block:
        raise TransactionManagementError("locked_send_state needs an open transaction.")
    from .models import Subscription

    sql = (
        f"SELECT status, access_ended_at FROM {Subscription._meta.db_table} "  # noqa: S608
        "WHERE workspace_id = %s FOR SHARE"
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [workspace.pk])
        row = cursor.fetchone()
        if row is None:  # every workspace has one; create it like any first use does
            from . import services

            services.get_subscription(workspace)
            cursor.execute(sql, [workspace.pk])
            row = cursor.fetchone()
    status, access_ended_at = row
    return SendState(status=status, access_ended_at=access_ended_at)


def _usage(workspace, metric: str) -> int:
    from . import services

    return services.usage_count(workspace, metric)


def has_feature(workspace, feature: str) -> bool:
    """Whether the workspace's plan includes ``feature``."""
    _check_feature(feature)
    return feature in get_entitlements(workspace).features


def remaining_quota(workspace, metric: str) -> int | None:
    """Units of ``metric`` the workspace can still add; ``None`` means unlimited."""
    _check_metric(metric)
    entitlements = get_entitlements(workspace)
    if entitlements.restricted:
        if entitlements.status != AWAITING_PAYMENT or metric not in AWAITING_PAYMENT_FLOORS:
            return 0
        used = _usage(workspace, metric)
        return max(entitlements.baseline_limit(metric, used) - used, 0)
    limit = entitlements.limits[metric]
    if limit is None:
        return None
    return max(limit - _usage(workspace, metric), 0)


def check_quota(workspace, metric: str, amount: int = 1) -> None:
    """Raise :class:`QuotaExceeded` (409 ``quota_exceeded``) if ``amount`` more would exceed it."""
    _check_metric(metric)
    entitlements = get_entitlements(workspace)
    limit = None if entitlements.restricted else entitlements.limits[metric]
    if amount <= 0 or (limit is None and not entitlements.restricted):
        return
    used = _usage(workspace, metric)
    if entitlements.restricted:
        limit = entitlements.baseline_limit(metric, used)
        if used + amount <= limit:
            return
        label = _METRIC_LABELS[metric]
        if entitlements.status == AWAITING_PAYMENT:
            message = f"Start your trial or choose a plan to add more {label}."
        else:
            message = (
                f"This workspace's subscription is {entitlements.status}. "
                f"Choose a plan to add more {label}."
            )
        raise QuotaExceeded(message, metric=metric, limit=limit, used=used)
    if used + amount > limit:
        raise QuotaExceeded(metric=metric, limit=limit, used=used)


def record_usage(workspace, metric: str, amount: int, *, key: str) -> None:
    """Record ``amount`` units of ``metric``. Idempotent on ``key``: repeats are ignored."""
    _check_metric(metric)
    if not key:
        raise ValueError("record_usage needs a non-empty idempotency key.")
    if len(key) > 255:
        raise ValueError("record_usage keys are limited to 255 characters.")
    from .models import UsageRecord

    UsageRecord.objects.bulk_create(
        [UsageRecord(workspace=workspace, metric=metric, amount=amount, key=key)],
        ignore_conflicts=True,
    )
