"""WhatsApp Business Account onboarding (Embedded Signup), sync and disconnect."""

import math
import re
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import exceptions

from apps.billing import entitlements
from common.events import AccountUpdate
from common.exceptions import Conflict, UpstreamUnavailable
from common.phone import InvalidPhoneNumber, normalize_e164

from . import limits
from .client import GraphAPIError, GraphClient, get_client
from .client.errors import (
    GraphPermissionError,
    InvalidParameterError,
    PhoneRegistrationError,
    TokenInvalidError,
)
from .models import PhoneNumber, WhatsAppBusinessAccount

MANAGEMENT_SCOPE = "whatsapp_business_management"
# Scopes the seller's token needs to create, connect and sync Meta catalogs.
CATALOG_SCOPES = ("catalog_management", "business_management")
RECONNECT_REQUIRED = "Reconnect required"
# ``account_update`` events after which our token no longer reaches the account.
DISCONNECT_EVENTS = frozenset({"PARTNER_REMOVED", "PARTNER_APP_UNINSTALLED", "ACCOUNT_DELETED"})
_NON_DIGITS = re.compile(r"\D")
META_ID = re.compile(r"^\d{1,64}$")

# Meta allows 10 registration requests per business number in a 72-hour moving window and then
# blocks registering that number for 72 hours (error 133016):
# https://developers.facebook.com/docs/whatsapp/cloud-api/reference/registration#limitations
# We stop below that, counting every call we make (a timed-out call may still have reached Meta).
REGISTRATION_WINDOW = timedelta(hours=72)
MAX_REGISTRATION_ATTEMPTS = 8
# Meta: "Two-step verification PIN incorrect."
PIN_MISMATCH_CODE = 133005
# A number that can send: registered for the Cloud API, or shared with the WhatsApp Business app.
LIVE_NUMBER = Q(is_coexistence=True) | Q(
    registration_status=PhoneNumber.RegistrationStatus.REGISTERED
)
# Good news that earlier releases wrote to the account's ``last_error``, where the dashboard shows
# it as a problem. Exact texts only, so a real error is never cleared; a number sync clears them.
OLD_GOOD_NEWS_NOTES = (
    "Meta account update: VERIFIED_ACCOUNT",
    "Meta account update: BUSINESS_VERIFICATION_STATUS_UPDATE",
    "Meta account update: DISABLED_UPDATE (REINSTATE)",
    "Meta account update: ACCOUNT_RESTRICTION lifted",
)
# The fields a sync copies from Meta (``apply_phone_data``).
SYNCED_FIELDS = (
    "display_phone_number",
    "phone_e164",
    "verified_name",
    "name_status",
    "quality_rating",
    "messaging_limit_tier",
    "messaging_limit_updated_at",
    "throughput_level",
    "platform_type",
    "code_verification_status",
    "meta_status",
    "last_synced_at",
    "updated_at",
)


class SignupRejected(exceptions.APIException):
    status_code = 400
    default_code = "signup_rejected"
    default_detail = "Embedded Signup could not be completed."


class MetaRequestFailed(exceptions.APIException):
    status_code = 400
    default_code = "meta_request_failed"
    default_detail = "Meta rejected the request."


class RegistrationAttemptsExceeded(exceptions.APIException):
    """429: this number had too many registration attempts in the window; see
    ``MAX_REGISTRATION_ATTEMPTS``."""

    status_code = 429
    default_code = "registration_attempts_exceeded"
    default_detail = "This number had too many registration attempts. Try again later."


class RegistrationLimitReached(PhoneRegistrationError):
    """Our own stop before Meta's registration limit. Raised instead of calling Meta, never
    retried, and shown on the number like Meta's refusals."""


def digits_only(value: str) -> str:
    return _NON_DIGITS.sub("", value or "")


def _clip(value: Any, length: int) -> str:
    return str(value or "")[:length]


def _api_error(exc: GraphAPIError) -> exceptions.APIException:
    """Translate a Graph error into an API error without leaking anything but Meta's message."""
    if exc.retryable:
        return UpstreamUnavailable()
    return MetaRequestFailed(exc.message or MetaRequestFailed.default_detail)


# --- Embedded Signup ---------------------------------------------------------------------------


def _verify_grant(debug: dict, waba_id: str) -> None:
    """The token must be valid, issued to our app and granted management of ``waba_id``."""
    granted = any(
        isinstance(scope, dict)
        and scope.get("scope") == MANAGEMENT_SCOPE
        and waba_id in {str(target) for target in scope.get("target_ids") or []}
        for scope in debug.get("granular_scopes") or []
    )
    if not (
        debug.get("is_valid") is True
        and str(debug.get("app_id", "")) == str(settings.META_APP_ID)
        and granted
    ):
        raise SignupRejected(
            "The signup did not grant this app access to that WhatsApp Business Account.",
            code="waba_not_granted",
        )


def owner_business_id(waba_data: dict) -> str:
    """The Meta business portfolio id from a ``get_waba`` response, or ``""``."""
    info = waba_data.get("owner_business_info") if isinstance(waba_data, dict) else None
    business_id = info.get("id") if isinstance(info, dict) else None
    if not isinstance(business_id, str | int) or isinstance(business_id, bool):
        return ""
    business_id = str(business_id)
    return business_id if META_ID.fullmatch(business_id) else ""


def _token_expiry(debug: dict) -> datetime | None:
    expires_at = debug.get("expires_at")
    if not isinstance(expires_at, int | float) or expires_at <= 0:
        return None
    return datetime.fromtimestamp(expires_at, tz=UTC)


def apply_phone_data(phone: PhoneNumber, data: dict) -> None:
    """Copy Meta's phone number fields onto ``phone``. Absent keys keep their current value."""
    if data.get("display_phone_number"):
        phone.display_phone_number = _clip(data["display_phone_number"], 32)
        try:
            phone.phone_e164 = normalize_e164(phone.display_phone_number)
        except InvalidPhoneNumber:
            phone.phone_e164 = ""
    if "verified_name" in data:
        phone.verified_name = _clip(data["verified_name"], 255)
    if "name_status" in data:
        phone.name_status = _clip(data["name_status"], 32)
    if "quality_rating" in data:
        rating = str(data["quality_rating"] or "").upper()
        phone.quality_rating = (
            rating
            if rating in PhoneNumber.QualityRating.values
            else PhoneNumber.QualityRating.UNKNOWN
        )
    tier = limits.tier_from_phone_data(data)
    if tier is not None:
        phone.messaging_limit_tier = tier
        phone.messaging_limit_updated_at = timezone.now()
    if isinstance(data.get("throughput"), dict):
        phone.throughput_level = _clip(data["throughput"].get("level"), 32)
    if "platform_type" in data:
        phone.platform_type = _clip(data["platform_type"], 32)
    if "code_verification_status" in data:
        phone.code_verification_status = _clip(data["code_verification_status"], 32)
    if "status" in data:
        phone.meta_status = _clip(data["status"], 32)


def _check_number_quota(workspace, number_ids: set[str]) -> None:
    """Numbers new to the workspace (or deregistered ones coming back) count toward the plan's
    ``whatsapp_numbers`` limit; numbers already connected here don't, so reconnecting and
    re-syncing are never blocked. Raises ``QuotaExceeded`` before anything is stored."""
    connected = (
        PhoneNumber.objects.filter(workspace=workspace, phone_number_id__in=number_ids)
        .exclude(registration_status=PhoneNumber.RegistrationStatus.DEREGISTERED)
        .count()
    )
    new_numbers = len(number_ids) - connected
    if new_numbers > 0:
        entitlements.check_quota(workspace, entitlements.WHATSAPP_NUMBERS, amount=new_numbers)


def complete_embedded_signup(
    *,
    workspace,
    user,
    code: str,
    waba_id: str,
    phone_number_id: str | None = None,
    business_id: str = "",
    coexistence: bool = False,
) -> WhatsAppBusinessAccount:
    """Exchange the Embedded Signup code, verify the grant and store the WABA and its numbers.

    Webhook subscription and phone registration continue in ``whatsapp.finish_onboarding``.
    """
    app_client = get_client()
    try:
        token = app_client.exchange_code(code).get("access_token")
    except GraphAPIError as exc:
        if exc.retryable:
            raise UpstreamUnavailable() from None
        raise SignupRejected(
            "The signup code is invalid or has expired. Please try again.",
            code="signup_code_invalid",
        ) from None
    if not token:
        raise SignupRejected("Meta did not return an access token.", code="signup_code_invalid")

    try:
        debug = app_client.debug_token(token)
    except GraphAPIError as exc:
        raise _api_error(exc) from None
    _verify_grant(debug, waba_id)

    customer_client = get_client(token)
    try:
        waba_data = customer_client.get_waba(waba_id)
        numbers = customer_client.list_phone_numbers(waba_id)
    except GraphAPIError as exc:
        raise _api_error(exc) from None

    number_ids = {str(number.get("id")) for number in numbers}
    if phone_number_id and phone_number_id not in number_ids:
        raise SignupRejected(
            "That phone number does not belong to the WhatsApp Business Account.",
            code="phone_number_not_in_waba",
        )

    with transaction.atomic():
        waba = WhatsAppBusinessAccount.objects.select_for_update().filter(waba_id=waba_id).first()
        if waba is not None and waba.workspace_id != workspace.pk:
            raise Conflict(
                "This WhatsApp Business Account is connected to another workspace.",
                code="waba_already_connected",
            )
        foreign_numbers = PhoneNumber.objects.filter(phone_number_id__in=number_ids).exclude(
            workspace=workspace
        )
        if foreign_numbers.exists():
            raise Conflict(
                "A phone number on this account is connected to another workspace.",
                code="phone_number_already_connected",
            )
        _check_number_quota(workspace, number_ids)

        registration_dropped = waba is not None and disconnect_dropped_registration(waba)
        waba = waba or WhatsAppBusinessAccount(workspace=workspace, waba_id=waba_id)
        waba.business_id = owner_business_id(waba_data) or business_id or waba.business_id
        waba.name = _clip(waba_data.get("name"), 255)
        waba.currency = _clip(waba_data.get("currency"), 8)
        waba.timezone_id = _clip(waba_data.get("timezone_id"), 16)
        waba.message_template_namespace = _clip(waba_data.get("message_template_namespace"), 128)
        waba.access_token = token
        waba.token_expires_at = _token_expiry(debug)
        waba.status = WhatsAppBusinessAccount.Status.PENDING
        waba.onboarding_status = WhatsAppBusinessAccount.OnboardingStatus.CODE_EXCHANGED
        waba.subscribed_at = None
        waba.last_error = ""
        waba.connected_by = user
        waba.save()
        if registration_dropped:
            # Disconnecting resets them too; this covers accounts disconnected before it did.
            reset_registration(waba)

        existing = {
            phone.phone_number_id: phone
            for phone in PhoneNumber.objects.select_for_update().filter(
                phone_number_id__in=number_ids
            )
        }
        phones: list[PhoneNumber] = []
        for number in numbers:
            number_id = str(number.get("id"))
            phone = existing.get(number_id) or PhoneNumber(
                workspace=workspace, waba=waba, phone_number_id=number_id
            )
            phone.waba = waba
            apply_phone_data(phone, number)
            if coexistence and number_id == phone_number_id:
                phone.is_coexistence = True
            phone.last_synced_at = timezone.now()
            phone.save()
            phones.append(phone)

        if phones and not PhoneNumber.objects.filter(workspace=workspace, is_default=True).exists():
            default = next((p for p in phones if p.phone_number_id == phone_number_id), phones[0])
            default.is_default = True
            default.save(update_fields=["is_default", "updated_at"])

        chosen = next((p for p in phones if p.phone_number_id == phone_number_id), None)
        # With one number there is nothing to choose between. Leaving the argument out then means a
        # worker still on the previous release (mid-deploy) can run the task.
        several = waba.phone_numbers.count() > 1
        enqueue_finish_onboarding(waba, chosen if several else None)

    waba.refresh_from_db()
    return waba


def enqueue_finish_onboarding(
    waba: WhatsAppBusinessAccount, chosen: PhoneNumber | None = None
) -> None:
    """``chosen`` is the number picked in Embedded Signup; it decides the result."""
    from .tasks import finish_onboarding

    args = [str(waba.pk)] if chosen is None else [str(waba.pk), str(chosen.pk)]
    transaction.on_commit(lambda: finish_onboarding.delay(*args))


# --- Onboarding steps (used by tasks) ----------------------------------------------------------


def generate_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def is_live(phone: PhoneNumber) -> bool:
    """Whether the number can send: registered, or shared with the WhatsApp Business app."""
    return (
        phone.is_coexistence
        or phone.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
    )


def mark_registration_failed(phone: PhoneNumber, exc: GraphAPIError) -> None:
    """The seller's PIN this attempt sent (``phone.pending_pin``) is dropped: we keep ours unless
    Meta accepts theirs. A PIN the seller entered after ``phone`` was loaded stays to be tried."""
    phone.registration_status = PhoneNumber.RegistrationStatus.FAILED
    phone.last_error = exc.message or type(exc).__name__
    phone.last_error_code = exc.code
    fields = ["registration_status", "last_error", "last_error_code", "updated_at"]
    with transaction.atomic():
        waiting = (
            PhoneNumber.objects.select_for_update()
            .values_list("pending_pin", flat=True)
            .filter(pk=phone.pk)
            .first()
        )
        if phone.pending_pin and waiting == phone.pending_pin:
            waiting = ""
            fields.append("pending_pin")
        phone.pending_pin = waiting or ""
        phone.save(update_fields=fields)


def _recent_attempts(stored: Any, now: datetime) -> list[datetime]:
    """Registration attempts within the window, oldest first. Ignores malformed entries."""
    attempts = []
    for value in stored if isinstance(stored, list) else []:
        try:
            at = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if at.tzinfo is not None and now - at < REGISTRATION_WINDOW:
            attempts.append(at)
    return sorted(attempts)


def registration_blocked_until(phone: PhoneNumber, now: datetime | None = None) -> datetime | None:
    """When the next registration attempt is allowed, or None if one is allowed now."""
    now = now or timezone.now()
    attempts = _recent_attempts(phone.registration_attempts, now)
    if len(attempts) < MAX_REGISTRATION_ATTEMPTS:
        return None
    return attempts[-MAX_REGISTRATION_ATTEMPTS] + REGISTRATION_WINDOW


def registration_limit_message(until: datetime, now: datetime | None = None) -> str:
    hours = max(1, math.ceil((until - (now or timezone.now())).total_seconds() / 3600))
    return (
        f"Registration was tried {MAX_REGISTRATION_ATTEMPTS} times for this number in the last "
        "72 hours. Meta blocks a number for 72 hours after too many attempts, so we've paused "
        f"them. Try again in about {hours} hour{'s' if hours != 1 else ''}."
    )


def _record_registration_attempt(phone: PhoneNumber) -> None:
    """Count a call to Meta's register endpoint, or raise ``RegistrationLimitReached`` instead
    when the number is at our limit. The row lock keeps parallel tasks from overcounting."""
    now = timezone.now()
    with transaction.atomic():
        stored = (
            PhoneNumber.objects.select_for_update()
            .values_list("registration_attempts", flat=True)
            .get(pk=phone.pk)
        )
        attempts = _recent_attempts(stored, now)
        if len(attempts) >= MAX_REGISTRATION_ATTEMPTS:
            until = attempts[-MAX_REGISTRATION_ATTEMPTS] + REGISTRATION_WINDOW
            raise RegistrationLimitReached(registration_limit_message(until, now))
        phone.registration_attempts = [at.isoformat() for at in [*attempts, now]]
        PhoneNumber.objects.filter(pk=phone.pk).update(
            registration_attempts=phone.registration_attempts, updated_at=now
        )


def register_phone_number(phone: PhoneNumber, client: GraphClient) -> None:
    """Register ``phone`` for Cloud API. The PIN is stored (encrypted) before calling Meta, so a
    crash after Meta accepted it can retry with the same PIN.

    A PIN the seller entered (``pending_pin``) is tried instead of ours; it replaces ours only
    when Meta accepts it, and a refusal drops it.
    """
    if is_live(phone):
        return
    if not phone.pin:
        phone.pin = generate_pin()
        phone.save(update_fields=["pin", "updated_at"])
    pin = phone.pending_pin or phone.pin
    try:
        _record_registration_attempt(phone)
        client.register_phone(phone.phone_number_id, pin)
    except GraphAPIError as exc:
        if not exc.retryable:
            mark_registration_failed(phone, exc)
        raise
    phone.registration_status = PhoneNumber.RegistrationStatus.REGISTERED
    phone.last_error = ""
    phone.last_error_code = None
    fields = ["registration_status", "last_error", "last_error_code", "updated_at"]
    if phone.pending_pin:
        phone.pin, phone.pending_pin = phone.pending_pin, ""
        fields += ["pin", "pending_pin"]
    phone.save(update_fields=fields)


def replace_failed_default(waba: WhatsAppBusinessAccount) -> None:
    """Move the default to a number that can send when Meta refused the default one."""
    phones = list(PhoneNumber.objects.filter(waba=waba))
    failed = PhoneNumber.RegistrationStatus.FAILED
    if any(p.is_default and not is_live(p) and p.registration_status == failed for p in phones):
        live = next(filter(is_live, phones), None)
        if live is not None:
            set_default_phone_number(live)


# --- Numbers Meta no longer has as registered ---------------------------------------------------

# Codes on a failed message after which Meta may no longer have the number as registered: 133010
# "Phone number not registered on the WhatsApp Business Platform." and 131045 "Message failed to
# send due to a phone number registration error." (Meta's error code reference). UpChatz's own
# check stops sends from a number it has as not registered, so these come only while it still has
# the number as registered. The number is marked failed only when Meta's phone number data agrees,
# so that "Retry registration" shows on the WhatsApp page; nothing is registered by itself.
UNREGISTERED_ERROR_CODES = frozenset({"133010", "131045"})
# Meta's documented platforms of a number (`host_platform` in the Phone Numbers API reference:
# CLOUD_API, ON_PREMISE, NOT_APPLICABLE; read here as `platform_type`). Only the two that aren't
# the Cloud API confirm the error; CLOUD_API, an unknown value or no value changes nothing. Meta
# doesn't document which of them a deregistered number shows.
UNREGISTERED_PLATFORMS = frozenset({"NOT_APPLICABLE", "ON_PREMISE"})
# A message accepted after a failure is created at most this long before it is sent (dispatch
# retries take minutes): bounds the proof query to the (workspace, created_at) index.
ACCEPTED_SINCE_LOOKBACK = timedelta(hours=1)
UNREGISTERED_BY_META = (
    "Meta says this number isn't registered on WhatsApp any more. Choose Retry registration in "
    "the number's menu to register it again."
)


def _sent_before_registration(stored: Any, attempted_at: datetime) -> bool:
    """Whether a message sent at ``attempted_at`` predates the number's latest registration call
    (a late or replayed failure must not undo a registration made since)."""
    latest = None
    for value in stored if isinstance(stored, list) else []:
        try:
            at = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if at.tzinfo is not None and (latest is None or at > latest):
            latest = at
    return latest is not None and attempted_at < latest


def may_mark_unregistered(phone: PhoneNumber, attempted_at: datetime) -> bool:
    """Whether a 133010/131045 failure of a message sent at ``attempted_at`` may still mark
    ``phone`` failed: it is registered (not failed, pending or deregistered), not shared with the
    WhatsApp Business app, its account is connected, nothing re-registered it since, and Meta
    hasn't accepted a message from it since (proof that it still works)."""
    waba = phone.waba
    return (
        phone.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
        and not phone.is_coexistence
        and waba.status != WhatsAppBusinessAccount.Status.DISCONNECTED
        and bool(waba.access_token)
        and not _sent_before_registration(phone.registration_attempts, attempted_at)
        and not accepted_since(phone, attempted_at)
    )


def accepted_since(phone: PhoneNumber, attempted_at: datetime) -> bool:
    """Whether Meta accepted an outbound message from ``phone`` (it has a wamid and is sent,
    delivered or read) sent after ``attempted_at``. An existence check bounded by the
    (workspace, created_at) index; a message that failed later doesn't count."""
    from apps.inbox.models import Message

    Status = Message.Status
    return Message.objects.filter(
        workspace_id=phone.workspace_id,
        created_at__gte=attempted_at - ACCEPTED_SINCE_LOOKBACK,
        conversation__phone_number_id=phone.pk,
        direction=Message.Direction.OUTBOUND,
        wamid__isnull=False,
        status__in=(Status.SENT, Status.DELIVERED, Status.READ),
        sent_at__gt=attempted_at,
    ).exists()


def meta_shows_unregistered(phone: PhoneNumber, client: GraphClient | None = None) -> bool:
    """Ask Meta (one read of the number, no registration call) whether the number is still on the
    Cloud API. True only when Meta's answer names a documented platform other than the Cloud API:
    a missing, empty or unknown value never marks the number. Raises ``GraphAPIError``; the caller
    leaves the number as it is."""
    client = client or get_client(phone.waba.access_token)
    data = client.get_phone_number(phone.phone_number_id)
    platform = data.get("platform_type") if isinstance(data, Mapping) else None
    platform = str(platform or "").strip().upper()
    return platform in UNREGISTERED_PLATFORMS


def mark_unregistered_by_meta(phone: PhoneNumber, code: str, attempted_at: datetime) -> bool:
    """Mark ``phone`` failed after Meta confirmed it isn't registered. Conditional and locked, so
    many failures make one change. Uses no registration attempt. Returns whether it changed."""
    with transaction.atomic():
        row = (
            PhoneNumber.objects.select_for_update(of=("self",))
            .select_related("waba")
            .filter(pk=phone.pk)
            .first()
        )
        if row is None or not may_mark_unregistered(row, attempted_at):
            return False
        updated = PhoneNumber.objects.filter(
            pk=row.pk,
            registration_status=PhoneNumber.RegistrationStatus.REGISTERED,
            is_coexistence=False,
        ).update(
            registration_status=PhoneNumber.RegistrationStatus.FAILED,
            last_error=UNREGISTERED_BY_META,
            last_error_code=int(code),
            updated_at=timezone.now(),
        )
    return bool(updated)


def sync_phone_number(phone: PhoneNumber, client: GraphClient | None = None) -> PhoneNumber:
    """Copy Meta's details onto ``phone``. Saves only those fields: ``phone`` may have been loaded
    before a disconnect or a default change that a full save would undo."""
    client = client or get_client(phone.waba.access_token)
    data = client.get_phone_number(phone.phone_number_id)
    apply_phone_data(phone, data)
    phone.last_synced_at = timezone.now()
    phone.save(update_fields=SYNCED_FIELDS)
    # Meta answered, so an earlier refresh error is stale on a number that can send. A number
    # that can't keeps its registration error (checked on the row, not the loaded copy).
    cleared = (
        PhoneNumber.objects.filter(LIVE_NUMBER, pk=phone.pk)
        .filter(Q(last_error__gt="") | Q(last_error_code__isnull=False))
        .update(last_error="", last_error_code=None, updated_at=timezone.now())
    )
    if cleared:
        phone.last_error, phone.last_error_code = "", None
    WhatsAppBusinessAccount.objects.filter(
        pk=phone.waba_id, last_error__in=OLD_GOOD_NEWS_NOTES
    ).update(last_error="", updated_at=timezone.now())
    return phone


def record_refresh_error(phone: PhoneNumber, exc: GraphAPIError) -> None:
    """Show a failed refresh on a number that can send. On one that can't, its registration
    error stays: that is what the seller has to fix."""
    message = exc.message or type(exc).__name__
    rows = PhoneNumber.objects.filter(LIVE_NUMBER, pk=phone.pk)
    if rows.update(last_error=message, last_error_code=exc.code, updated_at=timezone.now()):
        phone.last_error, phone.last_error_code = message, exc.code


def reset_registration(waba: WhatsAppBusinessAccount) -> None:
    """After a disconnect, the account's numbers are registered again when it is reconnected:
    in between, the number may have been registered elsewhere or its PIN changed. Numbers shared
    with the WhatsApp Business app are never registered, and deregistered ones keep that state."""
    waba.phone_numbers.filter(
        is_coexistence=False,
        registration_status__in=[
            PhoneNumber.RegistrationStatus.REGISTERED,
            PhoneNumber.RegistrationStatus.FAILED,
        ],
    ).update(
        registration_status=PhoneNumber.RegistrationStatus.PENDING,
        last_error="",
        last_error_code=None,
        pending_pin="",
        updated_at=timezone.now(),
    )


def is_irrelevant_disconnect(waba: WhatsAppBusinessAccount, event: AccountUpdate) -> bool:
    """A disconnect that isn't about our current connection.

    Either another app was uninstalled, or it happened before the current connection: a late Meta
    retry, or an old delivery reprocessed after the customer reconnected. ``subscribed_at`` is when
    Meta last accepted our access; it is empty for the seconds a reconnect takes to subscribe.
    """
    if event.event.upper() not in DISCONNECT_EVENTS:
        return False
    waba_info = event.payload.get("waba_info")
    app_id = waba_info.get("partner_app_id") if isinstance(waba_info, Mapping) else None
    if app_id and settings.META_APP_ID and str(app_id) != str(settings.META_APP_ID):
        return True
    return bool(event.occurred_at and waba.subscribed_at and event.occurred_at < waba.subscribed_at)


def disconnect_dropped_registration(waba: WhatsAppBusinessAccount) -> bool:
    """Whether reconnecting ``waba`` has to register its numbers again: it was disconnected (by
    us or Meta's disconnect webhook), not only marked by ``mark_reconnect_required`` because Meta
    refused the token, which leaves the numbers registered at Meta."""
    return (
        waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED
        and waba.last_error != RECONNECT_REQUIRED
    )


def mark_reconnect_required(waba: WhatsAppBusinessAccount) -> None:
    waba.status = WhatsAppBusinessAccount.Status.DISCONNECTED
    waba.last_error = RECONNECT_REQUIRED
    waba.save(update_fields=["status", "last_error", "updated_at"])


def refresh_phone_number_now(phone: PhoneNumber) -> PhoneNumber:
    """Synchronous refresh for the API. Raises API errors."""
    waba = phone.waba
    if waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED or not waba.access_token:
        raise Conflict("Reconnect this WhatsApp Business Account first.", code="waba_disconnected")
    try:
        return sync_phone_number(phone)
    except TokenInvalidError:
        mark_reconnect_required(waba)
        raise Conflict(
            "Meta no longer accepts this account's access. Reconnect it.", code="reconnect_required"
        ) from None
    except GraphAPIError as exc:
        raise _api_error(exc) from None


# --- Account management ------------------------------------------------------------------------


def ensure_connected(waba: WhatsAppBusinessAccount) -> None:
    if waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED or not waba.access_token:
        raise Conflict("Reconnect this WhatsApp Business Account first.", code="waba_disconnected")


def onboarding_unfinished(waba: WhatsAppBusinessAccount) -> bool:
    """Whether running onboarding again would bring the account or one of its numbers live."""
    return (
        waba.status == WhatsAppBusinessAccount.Status.PENDING
        or PhoneNumber.objects.filter(waba=waba, is_coexistence=False)
        .exclude(registration_status=PhoneNumber.RegistrationStatus.REGISTERED)
        .exists()
    )


def resync_waba(waba: WhatsAppBusinessAccount) -> WhatsAppBusinessAccount:
    """Re-run onboarding: resubscribe webhooks, register pending numbers, refresh details."""
    ensure_connected(waba)
    with transaction.atomic():
        waba.subscribed_at = None
        waba.last_error = ""
        waba.save(update_fields=["subscribed_at", "last_error", "updated_at"])
        enqueue_finish_onboarding(waba)
    waba.refresh_from_db()
    return waba


def retry_registration(phone: PhoneNumber, pin: str | None = None) -> PhoneNumber:
    """Queue another registration. ``pin`` is the number's two-step verification PIN when it
    isn't ours (Meta error 133005); it is sent to Meta and kept only if Meta accepts it."""
    ensure_connected(phone.waba)
    if phone.is_coexistence:
        raise Conflict(
            "Numbers shared with the WhatsApp Business app are not registered.",
            code="coexistence_number",
        )
    registered = phone.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
    if not registered:
        now = timezone.now()
        until = registration_blocked_until(phone, now)
        if until is not None:
            raise RegistrationAttemptsExceeded(registration_limit_message(until, now))
    with transaction.atomic():
        if not registered:
            phone.registration_status = PhoneNumber.RegistrationStatus.PENDING
            phone.last_error = ""
            phone.last_error_code = None
            fields = ["registration_status", "last_error", "last_error_code", "updated_at"]
            if pin:
                phone.pending_pin = pin
                fields.append("pending_pin")
            phone.save(update_fields=fields)
        enqueue_finish_onboarding(phone.waba)
    phone.refresh_from_db()
    return phone


def set_default_phone_number(phone: PhoneNumber) -> PhoneNumber:
    if phone.waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED:
        raise Conflict("Reconnect this WhatsApp Business Account first.", code="waba_disconnected")
    with transaction.atomic():
        list(
            PhoneNumber.objects.select_for_update()
            .filter(workspace_id=phone.workspace_id)
            .values_list("pk", flat=True)
        )
        PhoneNumber.objects.filter(workspace_id=phone.workspace_id, is_default=True).exclude(
            pk=phone.pk
        ).update(is_default=False, updated_at=timezone.now())
        PhoneNumber.objects.filter(pk=phone.pk).update(is_default=True, updated_at=timezone.now())
    phone.refresh_from_db()
    return phone


def disconnect_waba(waba: WhatsAppBusinessAccount) -> None:
    """Unsubscribe our app from the WABA's webhooks and forget the token."""
    if waba.access_token:
        try:
            get_client(waba.access_token).unsubscribe_app(waba.waba_id)
        except (TokenInvalidError, GraphPermissionError, InvalidParameterError):
            pass  # Access already revoked or the subscription is gone.
        except GraphAPIError as exc:
            raise _api_error(exc) from None
    with transaction.atomic():
        waba.status = WhatsAppBusinessAccount.Status.DISCONNECTED
        waba.access_token = ""
        waba.token_expires_at = None
        waba.subscribed_at = None
        waba.save(
            update_fields=[
                "status",
                "access_token",
                "token_expires_at",
                "subscribed_at",
                "updated_at",
            ]
        )
        waba.phone_numbers.filter(is_default=True).update(
            is_default=False, updated_at=timezone.now()
        )
        reset_registration(waba)


# --- Commerce ----------------------------------------------------------------------------------


def _granted_scopes(debug: dict) -> set[str]:
    scopes = {scope for scope in debug.get("scopes") or [] if isinstance(scope, str)}
    scopes.update(
        entry["scope"]
        for entry in debug.get("granular_scopes") or []
        if isinstance(entry, dict) and isinstance(entry.get("scope"), str)
    )
    return scopes


def catalog_permissions_granted(waba: WhatsAppBusinessAccount) -> bool:
    """Whether the seller's token may manage Meta catalogs (``catalog_management`` and
    ``business_management``, read from ``debug_token``).

    Accounts connected without those scopes stay usable for messaging; they return False until
    the seller reconnects. Raises ``UpstreamUnavailable`` when Meta is unreachable.
    """
    if not waba.access_token:
        return False
    try:
        debug = get_client().debug_token(waba.access_token)
    except GraphAPIError as exc:
        if exc.retryable:
            raise UpstreamUnavailable() from None
        return False
    if debug.get("is_valid") is not True or str(debug.get("app_id", "")) != str(
        settings.META_APP_ID
    ):
        return False
    return set(CATALOG_SCOPES) <= _granted_scopes(debug)


def business_id_for(waba: WhatsAppBusinessAccount) -> str | None:
    """The seller's Meta business portfolio id: ``owner_business_info.id`` of the WABA.

    Asks Meta and stores a new value on the account; falls back to the stored id when Meta
    rejects the call or omits the field, and returns None when neither is known. Raises
    ``UpstreamUnavailable`` when Meta is unreachable.
    """
    if waba.access_token:
        try:
            business_id = owner_business_id(get_client(waba.access_token).get_waba(waba.waba_id))
        except GraphAPIError as exc:
            if exc.retryable:
                raise UpstreamUnavailable() from None
            business_id = ""
        if business_id and business_id != waba.business_id:
            waba.business_id = business_id
            waba.save(update_fields=["business_id", "updated_at"])
    return waba.business_id or None
