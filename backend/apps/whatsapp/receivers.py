"""React to Meta webhook events parsed by the webhooks app. Every receiver is idempotent."""

import logging
from collections.abc import Mapping
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.dispatch import receiver
from django.utils import timezone

from common.events import (
    AccountUpdate,
    BusinessCapabilityUpdate,
    MessageDeliveryUpdated,
    PhoneNumberQualityUpdate,
    account_updated,
    business_capability_updated,
    message_delivery_updated,
    phone_number_quality_updated,
)

from . import limits
from .models import PhoneNumber, WhatsAppBusinessAccount
from .services import (
    DISCONNECT_EVENTS,
    UNREGISTERED_ERROR_CODES,
    digits_only,
    is_irrelevant_disconnect,
    reset_registration,
)

Status = WhatsAppBusinessAccount.Status

logger = logging.getLogger(__name__)

RESTRICT_EVENTS = frozenset({"ACCOUNT_VIOLATION", "ACCOUNT_RESTRICTION"})
# Notes this receiver writes to ``last_error``, which the dashboard shows as a problem from Meta.
# Good news (VERIFIED_ACCOUNT, BUSINESS_VERIFICATION_STATUS_UPDATE) is not written there.
NOTE_PREFIX = "Meta account update:"


@receiver(phone_number_quality_updated)
def on_phone_number_quality_updated(sender, event: PhoneNumberQualityUpdate, **kwargs) -> None:
    from .tasks import refresh_phone_number

    digits = digits_only(event.display_phone_number)
    if not digits:
        return
    candidates = PhoneNumber.objects.filter(
        waba__waba_id=event.waba_id,
        waba__workspace_id=event.workspace_id,
        workspace_id=event.workspace_id,
    )
    phone = next((p for p in candidates if digits_only(p.display_phone_number) == digits), None)
    if phone is None:
        return
    # ``current_limit`` is never read: Meta removed it in February 2026, and on
    # THROUGHPUT_UPGRADE it held the throughput level ("TIER_UNLIMITED"), not the messaging limit.
    tier = limits.tier_from_limit_value(event.max_daily_conversations_per_business)
    if tier:
        set_portfolio_tier(phone.waba, tier)
    phone_pk = str(phone.pk)
    transaction.on_commit(lambda: refresh_phone_number.delay(phone_pk))


def portfolio_numbers(waba: WhatsAppBusinessAccount):
    """The numbers of ``waba`` and of the workspace's other accounts in the same portfolio."""
    numbers = PhoneNumber.objects.filter(workspace_id=waba.workspace_id)
    if waba.business_id:
        return numbers.filter(waba__business_id=waba.business_id)
    return numbers.filter(waba=waba)


def set_portfolio_tier(waba: WhatsAppBusinessAccount, tier: str, *, read_at=None) -> int:
    """Store the business portfolio's messaging limit on every number of the portfolio in this
    workspace (other workspaces' rows never change). ``read_at`` is when Meta sent it: a number
    whose tier was read later than that (a newer sync or webhook) keeps its value."""
    numbers = portfolio_numbers(waba)
    if read_at is not None:
        numbers = numbers.filter(
            Q(messaging_limit_updated_at__isnull=True) | Q(messaging_limit_updated_at__lte=read_at)
        )
    now = timezone.now()
    return numbers.update(
        messaging_limit_tier=tier, messaging_limit_updated_at=read_at or now, updated_at=now
    )


@receiver(business_capability_updated, dispatch_uid="whatsapp.on_business_capability_updated")
def on_business_capability_updated(sender, event: BusinessCapabilityUpdate, **kwargs) -> None:
    from .tasks import refresh_phone_number

    tier = limits.tier_from_limit_value(
        event.max_daily_conversations_per_business
    ) or limits.tier_from_limit_value(event.max_daily_conversation_per_phone)
    waba = WhatsAppBusinessAccount.objects.filter(
        waba_id=event.waba_id, workspace_id=event.workspace_id
    ).first()
    if waba is None:
        return
    if tier:
        set_portfolio_tier(waba, tier, read_at=event.occurred_at)
    # Belt and braces: read the limit from Meta again for every number of the portfolio.
    for phone_pk in portfolio_numbers(waba).values_list("pk", flat=True):
        transaction.on_commit(lambda pk=str(phone_pk): refresh_phone_number.delay(pk))


def _value(payload: Mapping[str, Any], key: str) -> Any:
    """Look for ``key`` in the change value, tolerating a wrapped ``{"value": ...}`` payload."""
    if key in payload:
        return payload[key]
    inner = payload.get("value")
    return inner.get(key) if isinstance(inner, Mapping) else None


def _account_status(
    waba: WhatsAppBusinessAccount, event: AccountUpdate
) -> tuple[str, str | None] | None:
    """New ``(status, last_error)`` for an account update, or ``None`` to ignore it. A
    ``last_error`` of None leaves the current one alone."""
    name = event.event.upper()
    completed = waba.onboarding_status == WhatsAppBusinessAccount.OnboardingStatus.COMPLETED
    recovered = Status.ACTIVE if completed else Status.PENDING
    # Recovering clears our own note about the problem, never an error from setting up.
    cleared = "" if waba.last_error.startswith(NOTE_PREFIX) else None
    if name in DISCONNECT_EVENTS:
        logger.info("WABA %s disconnected by Meta event %s", waba.waba_id, name)
        return Status.DISCONNECTED, "This account was disconnected in Meta. Reconnect required"
    if name == "DISABLED_UPDATE":
        ban_info = _value(event.payload, "ban_info")
        ban_state = str(ban_info.get("waba_ban_state", "")) if isinstance(ban_info, Mapping) else ""
        if ban_state == "REINSTATE":
            return recovered, cleared
        if ban_state == "SCHEDULE_FOR_DISABLE":
            return Status.RESTRICTED, f"{NOTE_PREFIX} DISABLED_UPDATE (SCHEDULE_FOR_DISABLE)"
        return Status.DISABLED, f"{NOTE_PREFIX} DISABLED_UPDATE ({ban_state or 'DISABLE'})"
    if name in RESTRICT_EVENTS:
        if name == "ACCOUNT_RESTRICTION" and _value(event.payload, "restriction_info") == []:
            return recovered, cleared
        detail = _value(event.payload, "violation_info") or _value(
            event.payload, "restriction_info"
        )
        note = f"{NOTE_PREFIX} {name}"
        if isinstance(detail, Mapping) and detail.get("violation_type"):
            note = f"{note} ({detail['violation_type']})"
        return Status.RESTRICTED, note
    return None


@receiver(account_updated)
def on_account_updated(sender, event: AccountUpdate, **kwargs) -> None:
    waba = WhatsAppBusinessAccount.objects.filter(
        waba_id=event.waba_id, workspace_id=event.workspace_id
    ).first()
    if waba is None:
        return
    if waba.status == Status.DISCONNECTED:
        return  # Only a new Embedded Signup brings a disconnected account back.
    if is_irrelevant_disconnect(waba, event):
        return
    change = _account_status(waba, event)
    if change is None:
        return
    new_status, note = change
    fields: dict[str, Any] = {"status": new_status}
    if note is not None:
        fields["last_error"] = note[:1000]
    if new_status == Status.DISCONNECTED:
        fields.update(access_token="", token_expires_at=None, subscribed_at=None)
    if all(getattr(waba, name) == value for name, value in fields.items()):
        return
    for name, value in fields.items():
        setattr(waba, name, value)
    waba.save(update_fields=[*fields, "updated_at"])
    if new_status == Status.DISCONNECTED:
        waba.phone_numbers.filter(is_default=True).update(
            is_default=False, updated_at=timezone.now()
        )
        reset_registration(waba)


@receiver(message_delivery_updated, dispatch_uid="whatsapp.on_message_delivery_updated")
def on_message_delivery_updated(sender, event: MessageDeliveryUpdated, **kwargs) -> None:
    """A message failed with 133010 or 131045: check with Meta whether its sending number is
    still registered (``tasks.check_number_registration``). Only the number that sent it, in its
    own workspace; idempotent, as the check changes a number at most once."""
    code = str(event.error_code or "")
    if event.status != "failed" or code not in UNREGISTERED_ERROR_CODES:
        return
    from apps.inbox.models import Message

    row = (
        Message.objects.filter(pk=event.message_id, workspace_id=event.workspace_id)
        .values_list("conversation__phone_number_id", "sent_at")
        .first()
    )
    if row is None or row[0] is None:
        return
    phone_pk, sent_at = row
    # When the failed message was sent: our own send time, else the event's (an error at send).
    attempted_at = sent_at or event.occurred_at
    from .tasks import check_number_registration

    args = [str(phone_pk), code, attempted_at.isoformat()]
    transaction.on_commit(lambda: check_number_registration.delay(*args), robust=True)
