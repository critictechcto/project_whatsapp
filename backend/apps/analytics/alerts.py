"""Workspace alerts: the problems UpChatz already knows about, for the dashboard's banner, nav marks
and alerts list (``GET /api/v1/analytics/alerts/``).

Read-only over the other apps' rows, a fixed number of aggregate queries, no Meta calls. Each alert
clears itself: it is computed from the current state on every request, never stored. The only
write is :class:`~apps.analytics.models.AlertSeen`, for alerts that last until their page is
opened.

Levels: ``urgent`` means sending or selling is stopped; ``attention`` needs a look; ``info`` is
good to know. Setup steps (``setup``) are worded as a step to finish, not an error.

Single failed messages (131026, 131049 and the like) are never alerts. Meta codes that stop a whole
number or account are, while they last: the newest failure with such a code has no outbound
message accepted by Meta after it (a ``wamid`` and status sent, delivered or read) on the same
number or account (:func:`unresolved_failures`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db.models import Case, Count, F, Max, Q, Value, When
from django.utils import timezone

from apps.automations.models import AutomationRule, Flow
from apps.billing import entitlements
from apps.billing.models import Subscription
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.catalog.models import MetaCatalog
from apps.inbox.models import Message
from apps.message_templates.models import MessageTemplate
from apps.payments.models import PaymentAccount
from apps.seller_alerts.models import AlertMessage
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common.roles import Role

from .models import AlertSeen
from .schema_enums import ALERT_KINDS, ALERT_LEVELS

URGENT = "urgent"
ATTENTION = "attention"
INFO = "info"
LEVELS = ALERT_LEVELS
KINDS = ALERT_KINDS
KIND_ORDER = {kind: index for index, kind in enumerate(KINDS)}
LEVEL_ORDER = {level: index for index, level in enumerate(LEVELS)}

# How far back failed messages are read for the number- and account-level codes. A failure older
# than this with nothing sent since stops showing; the ``(workspace, created_at)`` index bounds it.
FAILURE_WINDOW = timedelta(days=30)
ACCEPTED = (Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ)
# A ``sent`` template only proves Meta charged for it once Meta's own "sent" webhook arrived (it
# carries the pricing category), or after this long without a failure webhook.
SENT_CONFIRMED_AFTER = timedelta(minutes=5)

# A finished campaign "with many failures": at least this many failed recipients, and at least
# this share of the recipients it tried to send to (total minus skipped).
MANY_FAILURES_MIN = 10
MANY_FAILURES_PERCENT = 20
# Finished campaigns older than this are never flagged (so old campaigns don't all appear at once).
FINISHED_WINDOW = timedelta(days=14)
# The newest finished campaigns checked for many failures, and the active ones read at most.
MAX_FINISHED = 5
MAX_ACTIVE = 20
# Problem templates read at most (newest first).
MAX_TEMPLATES = 20
# Meta's code for "Cloud API message throughput has been reached": the number's sending speed.
SPEED_LIMIT_CODE = "130429"
SPEED_LIMIT_WINDOW = timedelta(hours=1)

# A campaign paused with one of these codes folds into the urgent account or number alert for the
# same cause, when that alert is showing: code -> (alert kind, "account" or "number").
FOLD_INTO = {
    "131042": ("meta_payment", "account"),
    "190": ("access_lost", "account"),
    "0": ("access_lost", "account"),
    "102": ("access_lost", "account"),
    "whatsapp_not_connected": ("access_lost", "account"),
    "131031": ("account_restricted", "account"),
    "368": ("account_restricted", "account"),
    "133010": ("number_not_registered", "number"),
    "131045": ("number_not_registered", "number"),
    "phone_number_not_registered": ("number_not_registered", "number"),
    "131037": ("display_name_not_approved", "number"),
}

CAMPAIGN_FAILURES_SEEN = "campaign_failures"
TEMPLATE_REJECTED_SEEN = "template_rejected"
ORDER_ALERT_UNSENT_SEEN = "order_alert_unsent"
# ``seen_key`` prefixes that ``POST alerts/seen/`` accepts.
SEEN_PREFIXES = (CAMPAIGN_FAILURES_SEEN, TEMPLATE_REJECTED_SEEN, ORDER_ALERT_UNSENT_SEEN)

# Order alerts to the seller's own WhatsApp (``seller_alerts.AlertMessage``) that ended ``failed``
# this recently. The codes are seller_alerts' own (``services.NETWORK_UNKNOWN``, ``tasks.NOT_SENT``,
# ``tasks.EXPIRED``, ``tasks.ALERT_EXPIRES_AFTER``), repeated here so analytics reads only models.
ORDER_ALERT_WINDOW = timedelta(hours=48)
ORDER_ALERT_KINDS = (
    AlertMessage.Kind.NEW_ORDER,
    AlertMessage.Kind.NEW_BOOKING,
    AlertMessage.Kind.NEEDS_ATTENTION,
    AlertMessage.Kind.ORDER_CANCELLED,
)
# Meta may or may not have delivered it.
ORDER_ALERT_UNKNOWN = "network_unknown"
# The seller turned the alert off for that number, or the order is gone: not a problem.
ORDER_ALERT_NOT_SENT = "not_sent"
# Closed unsent by the sweep: after waiting 6 hours (the seller was never told in time, e.g. the
# workers were down), or sooner because the order moved on or the number or order is gone (the
# seller or buyer already acted, so only the 6-hour case counts).
ORDER_ALERT_EXPIRED = "expired"
ORDER_ALERT_EXPIRES_AFTER = timedelta(hours=6)

# A trial or a plan that ends without renewing by itself is flagged this long before its end.
ENDING_SOON = timedelta(days=3)
# Templates Meta rejected this recently are flagged until the member opens them.
REJECTED_WINDOW = timedelta(days=14)
# Campaigns that will still send their template: a paused or disabled one stops them.
CAMPAIGN_USING_STATUSES = (
    Campaign.Status.DRAFT,
    Campaign.Status.SCHEDULED,
    Campaign.Status.RUNNING,
    Campaign.Status.PAUSED,
)
SEND_TEMPLATE = "send_template"


@dataclass(frozen=True)
class FailureRule:
    """Meta codes after which every later message from the same number or account would fail too."""

    kind: str
    codes: frozenset[str]
    scope: str  # "number" or "account"
    level: str
    # Cleared only by a template message Meta confirmed (delivered, read, or a confirmed sent):
    # a free reply or a template still in flight doesn't prove Meta can charge the account.
    needs_confirmed_template: bool = False


# Meanings from Meta's error code reference (apps.campaigns.services.RESTRICTION_PAUSES).
PAYMENT_RULE = FailureRule(
    "meta_payment", frozenset({"131042"}), "account", URGENT, needs_confirmed_template=True
)
FAILURE_RULES = (
    PAYMENT_RULE,
    # The access token expired or was revoked (TokenInvalidError).
    FailureRule("access_lost", frozenset({"190", "0", "102"}), "account", URGENT),
    FailureRule("account_restricted", frozenset({"131031", "368"}), "account", URGENT),
    FailureRule("number_not_registered", frozenset({"133010", "131045"}), "number", URGENT),
    FailureRule("display_name_not_approved", frozenset({"131037"}), "number", URGENT),
    FailureRule("number_limited", frozenset({"131048"}), "number", ATTENTION),
    FailureRule(
        "template_category_limit",
        frozenset({"131064"}),
        "account",
        ATTENTION,
        needs_confirmed_template=True,
    ),
)


@dataclass
class UnresolvedFailure:
    rule: FailureRule
    waba_id: Any
    phone_id: Any  # None for an account-level rule
    code: str
    last_failed_at: datetime
    count: int


def _last_accepted(queryset) -> tuple[dict[Any, datetime], dict[Any, datetime]]:
    """The newest ``sent_at`` among ``queryset``'s messages, by number and by account."""
    by_phone: dict[Any, datetime] = {}
    by_waba: dict[Any, datetime] = {}
    rows = (
        queryset.values(
            phone_id=F("conversation__phone_number_id"),
            waba_id=F("conversation__phone_number__waba_id"),
        )
        .annotate(last=Max("sent_at"))
        .order_by()
    )
    for row in rows:
        by_phone[row["phone_id"]] = row["last"]
        current = by_waba.get(row["waba_id"])
        if current is None or row["last"] > current:
            by_waba[row["waba_id"]] = row["last"]
    return by_phone, by_waba


def unresolved_failures(
    workspace,
    rules=FAILURE_RULES,
    *,
    now: datetime | None = None,
    reconnected_at: dict[Any, datetime | None] | None = None,
) -> list[UnresolvedFailure]:
    """Number- or account-level failures that nothing sent since has cleared, on accounts that
    aren't disconnected. One query, plus one or two more only when there are such failures.

    ``reconnected_at`` (account id -> when Meta last accepted our access, ``subscribed_at``) drops
    lost-access failures from before the account was connected again."""
    now = now or timezone.now()
    since = now - FAILURE_WINDOW
    by_code = {code: rule for rule in rules for code in rule.codes}
    rows = list(
        Message.objects.filter(
            workspace=workspace,
            direction=Message.Direction.OUTBOUND,
            status=Message.Status.FAILED,
            error_code__in=list(by_code),
            created_at__gte=since,
            failed_at__isnull=False,
        )
        .exclude(
            conversation__phone_number__waba__status=WhatsAppBusinessAccount.Status.DISCONNECTED
        )
        .values(
            "error_code",
            phone_id=F("conversation__phone_number_id"),
            waba_id=F("conversation__phone_number__waba_id"),
        )
        .annotate(last=Max("failed_at"), count=Count("pk"))
        .order_by()
    )

    groups: dict[tuple, UnresolvedFailure] = {}
    for row in rows:
        rule = by_code[row["error_code"]]
        if rule.kind == "access_lost" and reconnected_at:
            connected = reconnected_at.get(row["waba_id"])
            if connected is not None and row["last"] <= connected:
                continue  # from before the account was connected again
        phone_id = row["phone_id"] if rule.scope == "number" else None
        key = (rule.kind, row["waba_id"], phone_id)
        group = groups.get(key)
        if group is None:
            groups[key] = UnresolvedFailure(
                rule, row["waba_id"], phone_id, row["error_code"], row["last"], row["count"]
            )
            continue
        group.count += row["count"]
        if row["last"] > group.last_failed_at:
            group.last_failed_at, group.code = row["last"], row["error_code"]
    if not groups:
        return []

    strict = [group for group in groups.values() if group.rule.needs_confirmed_template]
    loose = [group for group in groups.values() if not group.rule.needs_confirmed_template]
    by_phone: dict[Any, datetime] = {}
    by_waba: dict[Any, datetime] = {}
    if loose:
        by_phone, by_waba = _last_accepted(
            Message.objects.filter(
                workspace=workspace,
                direction=Message.Direction.OUTBOUND,
                status__in=ACCEPTED,
                wamid__isnull=False,
                created_at__gte=since,
                sent_at__gt=min(group.last_failed_at for group in loose),
            )
        )
    confirmed_by_waba: dict[Any, datetime] = {}
    if strict:
        # On the partial index ``inbox_msg_tmpl_sent_idx`` (workspace, sent_at): outbound template
        # messages with a wamid.
        _, confirmed_by_waba = _last_accepted(
            Message.objects.filter(
                workspace=workspace,
                direction=Message.Direction.OUTBOUND,
                type=Message.Type.TEMPLATE,
                wamid__isnull=False,
                sent_at__gt=min(group.last_failed_at for group in strict),
            ).filter(
                Q(status__in=(Message.Status.DELIVERED, Message.Status.READ))
                | (
                    Q(status=Message.Status.SENT)
                    & (~Q(pricing_category="") | Q(sent_at__lte=now - SENT_CONFIRMED_AFTER))
                )
            )
        )

    unresolved = []
    for group in groups.values():
        if group.rule.needs_confirmed_template:
            accepted = confirmed_by_waba.get(group.waba_id)
        elif group.rule.scope == "number":
            accepted = by_phone.get(group.phone_id)
        else:
            accepted = by_waba.get(group.waba_id)
        if accepted is None or accepted <= group.last_failed_at:
            unresolved.append(group)
    return unresolved


def payment_issue_active(workspace) -> bool:
    """Whether Meta's newest 131042 on one of the workspace's accounts is still unresolved."""
    return bool(unresolved_failures(workspace, (PAYMENT_RULE,)))


@dataclass
class Alert:
    kind: str
    level: str
    area: str
    subject: dict | None = None  # {"type", "id", "name"}
    code: str = ""
    count: int = 0
    since: datetime | None = None
    setup: bool = False
    # The lowest role that can act on it; members below it are told to ask an owner or admin.
    action_role: str = Role.ADMIN
    seen_key: str = ""
    # Campaigns this account or number problem paused ({"type", "id", "name"}), folded in so one
    # cause gives one alert.
    campaigns: list = field(default_factory=list)
    # Where a paused campaign folds in: (account alert kind, account or number id). Not serialized.
    fold_into: tuple | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject['id']}" if self.subject else self.kind


def _subject(kind: str, pk, name: str) -> dict:
    return {"type": kind, "id": str(pk), "name": name or ""}


def _waba_subject(waba: WhatsAppBusinessAccount) -> dict:
    return _subject("waba", waba.pk, waba.name or waba.waba_id)


def _phone_subject(phone: PhoneNumber) -> dict:
    return _subject("phone_number", phone.pk, phone.display_phone_number)


def _is_reconnect_required(waba: WhatsAppBusinessAccount) -> bool:
    """Disconnected because Meta stopped accepting our access (``mark_reconnect_required``) or
    disconnected it in Meta (the account-update webhook), not by the seller in UpChatz."""
    return (
        waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED
        and "reconnect required" in (waba.last_error or "").lower()
    )


def whatsapp_alerts(workspace, *, now: datetime) -> tuple[list[Alert], int]:
    """Alerts about the workspace's WhatsApp accounts and numbers, and how many accounts it has
    connected (so the dashboard names the account only when there is more than one)."""
    wabas = {
        waba.pk: waba
        for waba in WhatsAppBusinessAccount.objects.filter(workspace=workspace).only(
            "id",
            "waba_id",
            "name",
            "status",
            "onboarding_status",
            "last_error",
            "updated_at",
            "subscribed_at",
        )
    }
    phones = list(
        PhoneNumber.objects.filter(workspace=workspace)
        .only(
            "id",
            "waba_id",
            "display_phone_number",
            "quality_rating",
            "meta_status",
            "name_status",
            "registration_status",
            "is_coexistence",
            "updated_at",
            "last_synced_at",
        )
        .order_by("-is_default", "created_at", "pk")
    )
    disconnected = {
        pk
        for pk, waba in wabas.items()
        if waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED
    }
    alerts: dict[tuple[str, str], Alert] = {}

    def add(alert: Alert) -> None:
        alerts.setdefault((alert.kind, alert.subject["id"] if alert.subject else ""), alert)

    for waba in wabas.values():
        if _is_reconnect_required(waba):
            add(
                Alert("access_lost", URGENT, "whatsapp", _waba_subject(waba), since=waba.updated_at)
            )
        elif waba.pk in disconnected:
            continue
        elif waba.status in (
            WhatsAppBusinessAccount.Status.RESTRICTED,
            WhatsAppBusinessAccount.Status.DISABLED,
        ):
            add(
                Alert(
                    "account_restricted",
                    URGENT,
                    "whatsapp",
                    _waba_subject(waba),
                    since=waba.updated_at,
                )
            )
        elif waba.onboarding_status == WhatsAppBusinessAccount.OnboardingStatus.FAILED:
            add(
                Alert(
                    "whatsapp_setup_failed",
                    URGENT,
                    "whatsapp",
                    _waba_subject(waba),
                    since=waba.updated_at,
                )
            )

    live_phones = [phone for phone in phones if phone.waba_id not in disconnected]
    phones_by_pk = {phone.pk: phone for phone in phones}
    for phone in live_phones:
        if (
            phone.registration_status == PhoneNumber.RegistrationStatus.FAILED
            and not phone.is_coexistence
        ):
            add(
                Alert(
                    "number_not_registered",
                    URGENT,
                    "whatsapp",
                    _phone_subject(phone),
                    since=phone.updated_at,
                )
            )
        if (
            phone.quality_rating == PhoneNumber.QualityRating.RED
            or phone.meta_status.upper() == "FLAGGED"
        ):
            add(Alert("quality_low", ATTENTION, "whatsapp", _phone_subject(phone)))
        elif phone.quality_rating == PhoneNumber.QualityRating.YELLOW:
            add(Alert("quality_medium", INFO, "whatsapp", _phone_subject(phone)))
        if phone.name_status.upper() in ("DECLINED", "EXPIRED"):
            add(Alert("display_name_declined", ATTENTION, "whatsapp", _phone_subject(phone)))

    reconnected = {pk: waba.subscribed_at for pk, waba in wabas.items()}
    for failure in unresolved_failures(workspace, now=now, reconnected_at=reconnected):
        if failure.waba_id in disconnected or failure.waba_id not in wabas:
            continue
        if failure.rule.scope == "number":
            phone = phones_by_pk.get(failure.phone_id)
            if phone is None:
                continue
            subject = _phone_subject(phone)
        else:
            subject = _waba_subject(wabas[failure.waba_id])
        key = (failure.rule.kind, subject["id"])
        existing = alerts.get(key)
        if existing is not None:  # the stored state already says it; add Meta's code
            existing.code = existing.code or failure.code
            existing.count = failure.count
            continue
        alerts[key] = Alert(
            failure.rule.kind,
            failure.rule.level,
            "whatsapp",
            subject,
            code=failure.code,
            count=failure.count,
            since=failure.last_failed_at,
        )

    connected = [waba for pk, waba in wabas.items() if pk not in disconnected]
    reconnecting = any(alert.kind == "access_lost" for alert in alerts.values())
    if not live_phones and not reconnecting:
        add(Alert("whatsapp_not_connected", INFO, "whatsapp", setup=True))
    return list(alerts.values()), len(connected)


def campaign_alerts(workspace, *, now: datetime) -> list[Alert]:
    """Paused campaigns, running or paused ones hit by Meta's speed limit, and recently finished
    ones with many failures (``workspace_alerts`` drops those the member has opened since)."""
    if not entitlements.has_feature(workspace, entitlements.CAMPAIGNS):
        return []
    Status = Campaign.Status
    fields = (
        "id",
        "name",
        "status",
        "last_error",
        "last_error_code",
        "paused_at",
        "completed_at",
        "total_count",
        "skipped_count",
        "failed_count",
        "phone_number_id",
        "phone_number__waba_id",
    )
    active = list(
        Campaign.objects.filter(workspace=workspace, status__in=(Status.RUNNING, Status.PAUSED))
        .order_by("-updated_at")
        .values(*fields)[:MAX_ACTIVE]
    )
    finished = [
        row
        for row in Campaign.objects.filter(
            workspace=workspace,
            status__in=(Status.COMPLETED, Status.FAILED),
            completed_at__gte=now - FINISHED_WINDOW,
            failed_count__gte=MANY_FAILURES_MIN,
        )
        .order_by("-completed_at")
        .values(*fields)[:MAX_FINISHED]
        if row["failed_count"] * 100
        >= MANY_FAILURES_PERCENT * max(row["total_count"] - row["skipped_count"], 1)
    ]

    failures: dict[Any, dict[str, int]] = {}
    # 130429 failures of the last hour only: a campaign stays "affected" while it is being hit.
    speed_recent: dict[Any, int] = {}
    ids = [row["id"] for row in active if row["failed_count"]] + [row["id"] for row in finished]
    if ids:
        for row in (
            CampaignRecipient.objects.filter(
                workspace=workspace, campaign_id__in=ids, status=CampaignRecipient.Status.FAILED
            )
            .values("campaign_id", "error_code")
            .annotate(
                count=Count("pk"),
                recent=Count("pk", filter=Q(failed_at__gte=now - SPEED_LIMIT_WINDOW)),
            )
            .order_by()
        ):
            failures.setdefault(row["campaign_id"], {})[row["error_code"]] = row["count"]
            if row["error_code"] == SPEED_LIMIT_CODE:
                speed_recent[row["campaign_id"]] = row["recent"]

    alerts = []
    for row in active:
        subject = _subject("campaign", row["id"], row["name"])
        if Campaign.is_paused_by_problem(row["status"], row["last_error"], row["last_error_code"]):
            # Paused by UpChatz because of a problem, not by a member (notes don't count). The
            # code names the reason; "" shows the generic wording.
            code = Campaign.pause_code(row["last_error"], row["last_error_code"])
            target = FOLD_INTO.get(code)
            fold_into = None
            if target is not None:
                kind, scope = target
                scope_id = (
                    row["phone_number__waba_id"] if scope == "account" else row["phone_number_id"]
                )
                fold_into = (kind, str(scope_id))
            alerts.append(
                Alert(
                    "campaign_paused",
                    URGENT,
                    "campaigns",
                    subject,
                    code=code,
                    since=row["paused_at"],
                    fold_into=fold_into,
                )
            )
        speed = speed_recent.get(row["id"], 0)
        if speed:
            alerts.append(
                Alert(
                    "campaign_speed_limit",
                    ATTENTION,
                    "campaigns",
                    subject,
                    code=SPEED_LIMIT_CODE,
                    count=speed,
                )
            )

    candidates = []
    for row in finished:
        codes = failures.get(row["id"], {})
        top = max(codes.items(), key=lambda item: (item[1], item[0]), default=("", 0))[0]
        candidates.append(
            Alert(
                "campaign_failures",
                ATTENTION,
                "campaigns",
                _subject("campaign", row["id"], row["name"]),
                code=top,
                count=row["failed_count"],
                since=row["completed_at"],
                action_role=Role.VIEWER,
                seen_key=f"{CAMPAIGN_FAILURES_SEEN}:{row['id']}",
            )
        )
    # Filtered by what the member has seen in ``workspace_alerts``, with the template alerts.
    return alerts + candidates


def billing_alerts(workspace, *, now: datetime) -> list[Alert]:
    """The trial not started, a plan that has ended, a failed auto-pay charge being retried, and a
    trial or plan that ends soon without renewing by itself (billing-paid-trial.md)."""
    status = entitlements.get_entitlements(workspace).status
    Status = Subscription.Status
    if status == Status.AWAITING_PAYMENT:
        return [
            Alert("trial_not_started", ATTENTION, "billing", setup=True, action_role=Role.OWNER)
        ]
    if status in entitlements.ACCESS_ENDED_STATUSES:
        return [Alert("plan_ended", URGENT, "billing", action_role=Role.OWNER)]
    subscription = (
        Subscription.objects.filter(workspace=workspace)
        .only(
            "status",
            "trial_ends_at",
            "current_period_end",
            "cancel_at_period_end",
            "prepaid",
            "payment_grace_ends_at",
        )
        .first()
    )
    if subscription is None:
        return []
    soon = now + ENDING_SOON
    if subscription.status == Status.PENDING and subscription.payment_grace_ends_at:
        # Razorpay couldn't take the charge and retries it; access lasts until the deadline.
        return [
            Alert(
                "autopay_failed",
                ATTENTION,
                "billing",
                since=subscription.payment_grace_ends_at,
                action_role=Role.OWNER,
            )
        ]
    if subscription.status == Status.TRIALING:
        ends = subscription.trial_ends_at
        if ends and now < ends <= soon:
            return [Alert("trial_ending", ATTENTION, "billing", since=ends, action_role=Role.OWNER)]
        return []
    ends = subscription.current_period_end
    not_renewing = subscription.prepaid or subscription.cancel_at_period_end
    if subscription.status == Status.ACTIVE and not_renewing and ends and now < ends <= soon:
        return [Alert("plan_ending", ATTENTION, "billing", since=ends, action_role=Role.OWNER)]
    return []


def account_alerts(user) -> list[Alert]:
    """The member's own email, not confirmed yet (some actions need it when the API requires it)."""
    if getattr(user, "email_verified_at", None) is None:
        return [
            Alert("email_not_verified", ATTENTION, "account", setup=True, action_role=Role.VIEWER)
        ]
    return []


def _template_ids_in(actions, ids: set[str]) -> set[str]:
    """Template ids of ``send_template`` steps among ``actions`` (rule actions or flow nodes)."""
    found = set()
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict) or action.get("type") != SEND_TEMPLATE:
            continue
        template_id = str((action.get("config") or {}).get("template_id") or "")
        if template_id in ids:
            found.add(template_id)
    return found


def template_alerts(workspace, *, now: datetime) -> list[Alert]:
    """Templates Meta paused or disabled that a campaign, an active automation rule or an active
    flow still sends, and templates Meta rejected recently (until the member opens them)."""
    TStatus = MessageTemplate.Status
    rows = list(
        MessageTemplate.objects.filter(workspace=workspace)
        .filter(
            Q(status__in=(TStatus.PAUSED, TStatus.DISABLED))
            | Q(status=TStatus.REJECTED, updated_at__gte=now - REJECTED_WINDOW)
        )
        # Paused and disabled first, so recent rejections can't push them out of the limit.
        .order_by(
            Case(When(status=TStatus.REJECTED, then=Value(1)), default=Value(0)), "-updated_at"
        )
        .values("id", "name", "language", "status", "updated_at")[:MAX_TEMPLATES]
    )
    stopped = {str(row["id"]) for row in rows if row["status"] != TStatus.REJECTED}
    used: dict[str, int] = {}
    if stopped:
        # Only what the plan still lets send: campaigns, keyword rules and flows need their
        # features (the engines check them); first-message and away rules run on every plan.
        if entitlements.has_feature(workspace, entitlements.CAMPAIGNS):
            for template_id in Campaign.objects.filter(
                workspace=workspace, template_id__in=stopped, status__in=CAMPAIGN_USING_STATUSES
            ).values_list("template_id", flat=True):
                used[str(template_id)] = used.get(str(template_id), 0) + 1
        rules = AutomationRule.objects.filter(workspace=workspace, is_active=True)
        if not entitlements.has_feature(workspace, entitlements.KEYWORD_AUTOMATIONS):
            rules = rules.exclude(trigger=AutomationRule.Trigger.KEYWORD)
        for actions in rules.values_list("actions", flat=True):
            for template_id in _template_ids_in(actions, stopped):
                used[template_id] = used.get(template_id, 0) + 1
        if entitlements.has_feature(workspace, entitlements.CHATBOT_FLOWS):
            for graph in Flow.objects.filter(
                workspace=workspace, status=Flow.Status.ACTIVE, published_version__isnull=False
            ).values_list("published_version__graph", flat=True):
                nodes = graph.get("nodes") if isinstance(graph, dict) else None
                for template_id in _template_ids_in(nodes, stopped):
                    used[template_id] = used.get(template_id, 0) + 1

    alerts = []
    for row in rows:
        template_id = str(row["id"])
        subject = _subject("template", template_id, f"{row['name']} ({row['language']})")
        if row["status"] == TStatus.REJECTED:
            alerts.append(
                Alert(
                    "template_rejected",
                    ATTENTION,
                    "templates",
                    subject,
                    since=row["updated_at"],
                    action_role=Role.VIEWER,
                    seen_key=f"{TEMPLATE_REJECTED_SEEN}:{template_id}",
                )
            )
        elif used.get(template_id):
            kind = "template_disabled" if row["status"] == TStatus.DISABLED else "template_paused"
            alerts.append(
                Alert(
                    kind,
                    ATTENTION,
                    "templates",
                    subject,
                    count=used[template_id],
                    since=row["updated_at"],
                )
            )
    return alerts


def order_alert_unsent(workspace, *, now: datetime) -> Alert | None:
    """Order alerts to the seller's WhatsApp that failed in the last 48 hours: Meta's refusals,
    sends with no clear answer (``network_unknown``) and alerts that waited 6 hours unsent. One
    aggregate query, plus one for the newest row when there are any.

    Lasts until the member opens Orders (``seen_key`` names the newest failure, so a later one
    brings it back) or the window passes the newest failure."""
    failures = (
        AlertMessage.objects.filter(
            workspace=workspace,
            kind__in=ORDER_ALERT_KINDS,
            status=AlertMessage.Status.FAILED,
            updated_at__gte=now - ORDER_ALERT_WINDOW,
        )
        .exclude(error_code=ORDER_ALERT_NOT_SENT)
        # ``updated_at`` is when it was closed: sooner than 6 hours means the order moved on.
        .exclude(
            error_code=ORDER_ALERT_EXPIRED,
            updated_at__lt=F("created_at") + ORDER_ALERT_EXPIRES_AFTER,
        )
    )
    summary = failures.aggregate(
        count=Count("pk"),
        unknown=Count("pk", filter=Q(error_code=ORDER_ALERT_UNKNOWN)),
        last=Max("updated_at"),
    )
    if not summary["count"]:
        return None
    newest = failures.order_by("-updated_at", "-pk").values("pk", "error_code").first()
    if newest is None:  # closed rows don't change, but a row may have been deleted since
        return None
    return Alert(
        "order_alert_unsent",
        ATTENTION,
        "orders",
        # Any alert that may have reached the seller makes the wording "may not have reached".
        code=ORDER_ALERT_UNKNOWN if summary["unknown"] else newest["error_code"],
        count=summary["count"],
        since=summary["last"],
        action_role=Role.VIEWER,
        seen_key=f"{ORDER_ALERT_UNSENT_SEEN}:{newest['pk']}",
    )


def store_alerts(workspace, *, now: datetime) -> list[Alert]:
    """The store's payment gateway keys rejected, the Meta catalog connection broken, or order
    alerts that didn't reach the seller's WhatsApp: only what UpChatz stores
    (``PaymentAccount.status``, ``MetaCatalog.status``, ``AlertMessage.status``). Needs
    ``commerce``."""
    if not entitlements.has_feature(workspace, entitlements.COMMERCE):
        return []
    alerts = []
    unsent = order_alert_unsent(workspace, now=now)
    if unsent is not None:
        alerts.append(unsent)
    account = (
        PaymentAccount.objects.filter(workspace=workspace, status=PaymentAccount.Status.INVALID)
        .values("provider", "updated_at")
        .first()
    )
    if account is not None:
        alerts.append(
            Alert(
                "store_payment_invalid",
                ATTENTION,
                "store",
                since=account["updated_at"],
                code=account["provider"],
            )
        )
    for catalog in MetaCatalog.objects.filter(
        workspace=workspace,
        status__in=(MetaCatalog.Status.PERMISSIONS_MISSING, MetaCatalog.Status.ERROR),
    ).values("id", "catalog_name", "catalog_id", "status", "updated_at"):
        alerts.append(
            Alert(
                "catalog_problem",
                ATTENTION,
                "catalog",
                _subject(
                    "catalog", catalog["id"], catalog["catalog_name"] or catalog["catalog_id"]
                ),
                code=catalog["status"],
                since=catalog["updated_at"],
            )
        )
    return alerts


def _sort_key(alert: Alert):
    since = alert.since.timestamp() if alert.since else 0
    return (LEVEL_ORDER[alert.level], KIND_ORDER[alert.kind], -since, alert.key)


# The workspace's own alerts (not the member's email or seen state) are cached this long, like
# the other analytics reports. ``ANALYTICS_ALERTS_CACHE_SECONDS`` overrides it (0 turns it off).
CACHE_SECONDS = 30
# Part of the cache key: bump it whenever ``Alert`` or the set of rules changes, so a deploy never
# reads pickled alerts of the old shape or serves the old rules' result for 30 s (3: order alerts).
ALERTS_CACHE_VERSION = 3


def _fold_paused_campaigns(alerts: list[Alert]) -> list[Alert]:
    """A campaign paused by an account or number problem that has its own alert joins that alert
    (``campaigns``) instead of being a second urgent alert for the same cause."""
    targets = {(alert.kind, alert.subject["id"]): alert for alert in alerts if alert.subject}
    kept = []
    for alert in alerts:
        target = targets.get(alert.fold_into) if alert.fold_into else None
        if target is None:
            kept.append(alert)
            continue
        target.campaigns.append(alert.subject)
    return kept


def _workspace_part(workspace, *, now: datetime) -> tuple[list[Alert], int]:
    whatsapp, account_count = whatsapp_alerts(workspace, now=now)
    alerts = (
        whatsapp
        + campaign_alerts(workspace, now=now)
        + template_alerts(workspace, now=now)
        + billing_alerts(workspace, now=now)
        + store_alerts(workspace, now=now)
    )
    return _fold_paused_campaigns(alerts), account_count


def workspace_alerts(workspace, user, *, now: datetime | None = None) -> dict:
    """Every active alert of ``workspace`` for ``user``, most important first."""
    now = now or timezone.now()
    seconds = getattr(settings, "ANALYTICS_ALERTS_CACHE_SECONDS", CACHE_SECONDS)
    key = f"analytics:alerts:v{ALERTS_CACHE_VERSION}:{workspace.pk}"
    cached = cache.get(key) if seconds > 0 else None
    if cached is None:
        cached = _workspace_part(workspace, now=now)
        if seconds > 0:
            cache.set(key, cached, seconds)
    shared, account_count = cached
    alerts = [*shared, *account_alerts(user)]
    # Alerts that last until seen: one query for all of them.
    seen_keys = [alert.seen_key for alert in alerts if alert.seen_key]
    if seen_keys:
        seen = set(
            AlertSeen.objects.filter(workspace=workspace, user=user, key__in=seen_keys).values_list(
                "key", flat=True
            )
        )
        alerts = [alert for alert in alerts if alert.seen_key not in seen]
    alerts.sort(key=_sort_key)
    return {"alerts": alerts, "whatsapp_account_count": account_count}


def _seen_subject(value: str):
    """``(prefix, uuid)`` of a ``seen_key``, or None when it isn't one."""
    prefix, _, rest = value.partition(":")
    if prefix not in SEEN_PREFIXES:
        return None
    try:
        return prefix, uuid.UUID(rest)
    except ValueError:
        return None


def is_seen_key(value: str) -> bool:
    return _seen_subject(value) is not None


def mark_seen(workspace, user, key: str) -> bool:
    """Records that ``user`` opened the alert's page. False (nothing stored) unless the campaign,
    template or order alert it names is in ``workspace``, so the table only holds real subjects."""
    parsed = _seen_subject(key)
    if parsed is None:
        return False
    prefix, pk = parsed
    if prefix == CAMPAIGN_FAILURES_SEEN:
        subjects = Campaign.objects.all()
    elif prefix == TEMPLATE_REJECTED_SEEN:
        subjects = MessageTemplate.objects.all()
    else:
        subjects = AlertMessage.objects.filter(kind__in=ORDER_ALERT_KINDS)
    if not subjects.filter(workspace=workspace, pk=pk).exists():
        return False
    AlertSeen.objects.get_or_create(workspace=workspace, user=user, key=f"{prefix}:{pk}")
    return True
