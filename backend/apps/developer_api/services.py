"""The public send request: checks, then one transaction that reserves the reference, checks the
daily cap, saves the contact, records consent and queues the template through
``apps.inbox.sending``.

docs/contracts/developer-api.md, "POST messages/". A refused request never reserves its
reference, so the client can fix it and retry with the same reference. The request log is
written by ``request_log`` after this module is done.
"""

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework import exceptions
from rest_framework.exceptions import ErrorDetail

from apps.billing import entitlements
from apps.contacts import services as contact_services
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox import sending
from apps.inbox.models import Message
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.models import PhoneNumber
from common.exceptions import Conflict
from common.phone import to_wa_id

from . import policy
from .models import MAX_DAILY_LIMIT, ApiAccessFailure, ApiKey, ApiRequest, DeveloperApiSettings

IDEMPOTENCY_PREFIX = "developer-api:"
# The request log (docs/contracts/developer-api.md, "Request log" and its approved changes).
LOG_RETENTION = timedelta(days=90)
REFERENCE_RETENTION = timedelta(days=365)
FAILURE_RETENTION = timedelta(days=30)
DAILY_WINDOW = timedelta(hours=24)
ERROR_MESSAGE_MAX_LENGTH = 500
_TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9_.\- ]{1,512}$")
_REFERENCE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
_LANGUAGE_RE = re.compile(r"^[A-Za-z_\-]{1,16}$")


class ReferenceConflict(Conflict):
    default_code = "reference_conflict"
    default_detail = (
        "This reference was already used for a different message. Use a new reference for a "
        "new message, or send exactly the same request to get the first result again."
    )


class TemplateNotFound(policy.ApiError):
    status_code = 404
    default_code = "template_not_found"
    default_detail = "No template with this name on the sending number's WhatsApp account."


class LanguageRequired(policy.ApiError):
    default_code = "language_required"
    default_detail = "This template exists in more than one language. Send the language too."


class PhoneNumberNotFound(policy.ApiError):
    status_code = 404
    default_code = "phone_number_not_found"
    default_detail = "from_number isn't one of this workspace's WhatsApp numbers."


class WrongValueCount(policy.ApiError):
    default_code = "wrong_value_count"
    default_detail = "The number of values doesn't match the template."


class DailyLimitReached(exceptions.Throttled):
    """429 ``daily_limit_reached``: the workspace's cap of accepted requests per 24 hours."""

    default_code = "daily_limit_reached"

    def __init__(self, *, limit: int, wait: int) -> None:
        message = (
            f"This workspace's daily API limit ({limit} messages in 24 hours) is reached. "
            "An owner or admin can change it on the API page."
        )
        super().__init__(wait=wait, detail=message)
        self.default_detail = message
        self.detail = {"limit": limit, "retry_after": wait}


class ApiKeyCancelled(sending.SendPolicyError):
    """At dispatch: the key of the request was cancelled before the message went out."""

    default_code = "api_key_cancelled"
    default_detail = "Not sent: the API key was cancelled before it went out."


@dataclass
class Attempt:
    """What is known about a request so far; the request log is written from it."""

    api_key: ApiKey
    request_id: uuid.UUID = field(default_factory=uuid.uuid4)
    reference: str = ""
    reference_hash: str = ""
    body_hash: str = ""
    # The same hashes under SECRET_KEY_FALLBACKS, so a rotated secret doesn't forget references.
    reference_hashes: tuple[str, ...] = ()
    body_hashes: frozenset[str] = frozenset()
    phone: str = ""
    template_name: str = ""
    template_language: str = ""
    template_category: str = ""
    marketing_permission: bool = False
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Result:
    request: ApiRequest
    replayed: bool


# --- Hashes -------------------------------------------------------------------------------------


def _secrets() -> list[str]:
    return [settings.SECRET_KEY, *getattr(settings, "SECRET_KEY_FALLBACKS", [])]


def _keyed(kind: str, workspace_id, value: str, secret: str | None = None) -> str:
    """HMAC-SHA256 with the server's secret (``SECRET_KEY``) and a purpose label per kind and
    workspace: scrambled, not reversible by guessing (phone numbers and references are easy to
    guess without the secret)."""
    salt = f"upchatz.developer_api.{kind}.{workspace_id}"
    return salted_hmac(salt, value, secret=secret, algorithm="sha256").hexdigest()


def reference_hash(workspace_id, reference: str, secret: str | None = None) -> str:
    return _keyed("reference", workspace_id, reference, secret)


def reference_hashes(workspace_id, reference: str) -> tuple[str, ...]:
    """Under the current secret first, then each fallback secret."""
    return tuple(reference_hash(workspace_id, reference, secret) for secret in _secrets())


def body_hashes(workspace_id, data: dict[str, Any]) -> frozenset[str]:
    return frozenset(body_hash(workspace_id, data, secret) for secret in _secrets())


def body_hash(workspace_id, data: dict[str, Any], secret: str | None = None) -> str:
    """The validated request fields, in a fixed form (the key used is not part of it)."""
    canonical = {
        "phone": data["phone"],
        "name": data.get("name") or "",
        "template": data["template"],
        "language": data.get("language") or "",
        "values": list(data.get("values") or ()),
        "whatsapp_permission": bool(data.get("whatsapp_permission")),
        "marketing_permission": bool(data.get("marketing_permission")),
        "from_number": data.get("from_number") or "",
    }
    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return _keyed("body", workspace_id, encoded, secret)


def mask_phone(phone: str) -> str:
    """``+919876543210`` → ``+9198******10``."""
    if not phone:
        return ""
    if len(phone) <= 6:
        return phone[:2] + "*" * (len(phone) - 2)
    return phone[:5] + "*" * (len(phone) - 7) + phone[-2:]


# --- The request --------------------------------------------------------------------------------


def start(api_key: ApiKey, raw: Any, request_id: uuid.UUID) -> Attempt:
    """An attempt with the fields that can safely be read from the raw body (for the log):
    only values that already have the allowed shape, never the name, the phone or values."""
    attempt = Attempt(api_key=api_key, request_id=request_id)
    if isinstance(raw, dict):
        reference = raw.get("reference")
        if isinstance(reference, str) and _REFERENCE_RE.fullmatch(reference):
            attempt.reference = reference
        template = raw.get("template")
        if isinstance(template, str) and _TEMPLATE_NAME_RE.fullmatch(template):
            attempt.template_name = template
        language = raw.get("language")
        if isinstance(language, str) and _LANGUAGE_RE.fullmatch(language):
            attempt.template_language = language
    return attempt


def submit(attempt: Attempt, data: dict[str, Any]) -> Result:
    """Run every check, then accept the request (or replay the accepted one)."""
    api_key = attempt.api_key
    workspace = api_key.workspace
    attempt.data = data
    attempt.reference = data["reference"]
    attempt.reference_hash = reference_hash(workspace.pk, attempt.reference)
    attempt.phone = data["phone"]
    attempt.template_name = data["template"]
    attempt.template_language = data.get("language") or ""
    attempt.marketing_permission = bool(data.get("marketing_permission"))
    attempt.body_hash = body_hash(workspace.pk, data)
    attempt.reference_hashes = reference_hashes(workspace.pk, attempt.reference)
    attempt.body_hashes = body_hashes(workspace.pk, data)

    existing = _accepted(workspace, attempt.reference_hashes)
    if existing is not None:
        return _replay(existing, attempt)

    sending.check_can_send(workspace)
    phone_number = resolve_number(workspace, data.get("from_number") or "")
    sending.check_phone_number(phone_number)
    template = find_template(phone_number, attempt.template_name, attempt.template_language)
    attempt.template_language = template.language
    attempt.template_category = template.category
    policy.check_category(
        workspace, template.category, marketing_permission=attempt.marketing_permission
    )
    if template.status != MessageTemplate.Status.APPROVED:
        raise sending.TemplateNotApproved(
            f"The template {template.name} ({template.language}) is "
            f"{template.get_status_display().lower()}. Only approved templates can be sent."
        )
    if problem := policy.shape_problem(template):
        raise policy.TemplateNotSupported(problem)
    values = list(data.get("values") or ())
    expected = policy.body_variable_count(template)
    if len(values) != expected:
        raise WrongValueCount(
            f"The template {template.name} needs {expected} value(s), but {len(values)} were sent.",
            details={"expected": expected, "given": len(values)},
        )

    contact = Contact.objects.filter(workspace=workspace, phone_e164=attempt.phone).first()
    if contact is not None and contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT:
        raise sending.ContactOptedOut()
    if contact is None:
        entitlements.check_quota(workspace, entitlements.CONTACTS)
    return _accept(attempt, phone_number, template, values)


def _accept(attempt: Attempt, phone_number: PhoneNumber, template, values: list[str]) -> Result:
    api_key = attempt.api_key
    workspace = api_key.workspace
    now = timezone.now()
    try:
        with transaction.atomic():
            # Reserves the reference: a concurrent request with it waits here for this
            # transaction, then fails the unique constraint and gets the replay below.
            row = ApiRequest.objects.create(
                id=attempt.request_id,
                request_id=attempt.request_id,
                workspace=workspace,
                api_key=api_key,
                key_name=api_key.name,
                key_prefix=api_key.prefix,
                reference=attempt.reference,
                reference_hash=attempt.reference_hash,
                body_hash=attempt.body_hash,
                outcome=ApiRequest.Outcome.ACCEPTED,
                phone_masked=mask_phone(attempt.phone),
                template_name=template.name,
                template_language=template.language,
                template_category=template.category,
                marketing_permission=attempt.marketing_permission,
                permission_at=now,
            )
            _check_daily_limit(workspace, now)
            contact = _save_contact(workspace, attempt.phone, attempt.data.get("name") or "")
            if attempt.marketing_permission:
                contact_services.record_opt_in(
                    contact,
                    source=ConsentEvent.Source.API,
                    evidence=(
                        f"Developer API key '{api_key.name}', reference '{attempt.reference}'"
                    ),
                    occurred_at=now,
                )
            message = sending.send_message(
                workspace=workspace,
                contact=contact,
                content=sending.TemplateContent(template, body_params=values),
                phone_number=phone_number,
                source=Message.Source.API,
                source_ref=str(row.pk),
                # Keyed on this request, not the reference: a reference reused after it is
                # forgotten never meets an old message.
                idempotency_key=f"{IDEMPOTENCY_PREFIX}{row.pk}",
            )
            row.contact = contact
            row.message = message
            row.save(update_fields=["contact", "message", "updated_at"])
    except IntegrityError:
        existing = _accepted(workspace, attempt.reference_hashes)
        if existing is None:
            raise
        return _replay(existing, attempt)
    return Result(request=row, replayed=False)


def _check_daily_limit(workspace, now) -> None:
    """Inside the accept transaction, under a lock on the workspace's settings row, so the cap
    is exact under concurrency. Counts stored rows: holds when the cache is down."""
    settings_row = workspace_settings(workspace, lock=True)
    since = now - DAILY_WINDOW
    accepted = ApiRequest.objects.filter(
        workspace=workspace, outcome=ApiRequest.Outcome.ACCEPTED, created_at__gt=since
    )
    # This request's own row is already inserted (it reserved the reference).
    if accepted.count() <= settings_row.daily_limit:
        return
    oldest = accepted.order_by("created_at").values_list("created_at", flat=True).first()
    wait = math.ceil((oldest + DAILY_WINDOW - now).total_seconds()) if oldest else 3600
    raise DailyLimitReached(limit=settings_row.daily_limit, wait=max(1, wait))


def workspace_settings(workspace, *, lock: bool = False) -> DeveloperApiSettings:
    queryset = DeveloperApiSettings.objects
    if lock:
        queryset = queryset.select_for_update()
    row, _ = queryset.get_or_create(workspace=workspace)
    return row


def set_daily_limit(workspace, limit: int) -> DeveloperApiSettings:
    if not 1 <= limit <= MAX_DAILY_LIMIT:
        raise ValueError("daily_limit out of range")
    with transaction.atomic():
        row = workspace_settings(workspace, lock=True)
        row.daily_limit = limit
        row.save(update_fields=["daily_limit", "updated_at"])
    return row


def accepted_last_24h(workspace) -> int:
    return ApiRequest.objects.filter(
        workspace=workspace,
        outcome=ApiRequest.Outcome.ACCEPTED,
        created_at__gt=timezone.now() - DAILY_WINDOW,
    ).count()


def _save_contact(workspace, phone: str, name: str) -> Contact:
    """The contact for ``phone``, locked. A new contact gets ``name``; an existing contact's name
    is never overwritten (a blank one is filled). An opt-out is never undone: the locked row is
    checked again and the request refused."""
    name = name.strip()[:255]
    contact, created = Contact.objects.get_or_create(
        workspace=workspace,
        phone_e164=phone,
        defaults={"wa_id": to_wa_id(phone), "name": name},
    )
    contact = Contact.objects.select_for_update().get(pk=contact.pk)
    if contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT:
        raise sending.ContactOptedOut()
    if not created and name and not contact.name:
        contact.name = name
        contact.save(update_fields=["name", "updated_at"])
    return contact


def _accepted(workspace, hashes: tuple[str, ...]) -> ApiRequest | None:
    return (
        ApiRequest.objects.select_related("message")
        .filter(
            workspace=workspace,
            reference_hash__in=hashes,
            outcome=ApiRequest.Outcome.ACCEPTED,
        )
        .first()
    )


def _replay(existing: ApiRequest, attempt: Attempt) -> Result:
    if existing.body_hash not in (attempt.body_hashes or {attempt.body_hash}):
        raise ReferenceConflict()
    return Result(request=existing, replayed=True)


def accepted_body(result: Result, attempt: Attempt) -> dict[str, Any]:
    """The 202 answer. A replay of a stripped row is built from the repeated request itself
    (same body hash, so the same phone, template and reference)."""
    row = result.request
    message = row.message
    if message is not None:
        message_status = message.status
    else:
        message_status = None if row.stripped else Message.Status.QUEUED
    return {
        "id": row.pk,
        "reference": attempt.reference,
        "status": "accepted",
        "message_id": message.pk if message is not None else None,
        "message_status": message_status,
        "phone": attempt.phone,
        "template": {
            "name": row.template_name or attempt.template_name,
            "language": row.template_language or attempt.template_language,
            "category": row.template_category or None,
        },
        "created_at": row.created_at,
        "replayed": result.replayed,
    }


# --- Lookups ------------------------------------------------------------------------------------


def _digits_e164(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    return f"+{digits}" if digits else ""


def resolve_number(workspace, from_number: str) -> PhoneNumber:
    numbers = PhoneNumber.objects.select_related("waba").filter(workspace=workspace)
    if from_number:
        for number in numbers:
            if from_number in (number.phone_e164, _digits_e164(number.display_phone_number)):
                return number
        raise PhoneNumberNotFound()
    default = numbers.filter(is_default=True).first()
    if default is None:
        raise sending.WhatsAppNotConnected(
            "Connect a WhatsApp number and set a default number first."
        )
    return default


GONE_STATUSES = (MessageTemplate.Status.DELETED, MessageTemplate.Status.PENDING_DELETION)


def find_template(phone_number: PhoneNumber, name: str, language: str) -> MessageTemplate:
    """The template called ``name`` on the sending number's WhatsApp Business Account."""
    candidates = list(
        MessageTemplate.objects.filter(
            workspace_id=phone_number.workspace_id, waba_id=phone_number.waba_id, name=name
        )
        .exclude(status__in=GONE_STATUSES)
        .order_by("language")
    )
    languages = sorted({template.language for template in candidates})
    if language:
        for template in candidates:
            if template.language == language:
                return template
        message = (
            f"The template {name} has no '{language}' version. Its languages: "
            f"{', '.join(languages)}."
            if languages
            else None
        )
        raise TemplateNotFound(message, details={"languages": languages})
    if not candidates:
        raise TemplateNotFound(details={"languages": []})
    if len(candidates) > 1:
        raise LanguageRequired(
            f"The template {name} exists in {', '.join(languages)}. Send the language too.",
            details={"languages": languages},
        )
    return candidates[0]


# --- Errors for the log -------------------------------------------------------------------------


def error_code(exc: exceptions.APIException) -> str:
    if isinstance(exc, exceptions.ValidationError):
        return "invalid"
    detail = getattr(exc, "detail", None)
    if isinstance(detail, ErrorDetail) and detail.code:
        return str(detail.code)
    return str(getattr(exc, "default_code", "error"))


def error_message(exc: exceptions.APIException) -> str:
    """The message for the log: never a value from the request (field names only)."""
    if isinstance(exc, exceptions.ValidationError):
        fields = sorted(exc.detail) if isinstance(exc.detail, dict) else []
        named = f": {', '.join(str(name) for name in fields)}" if fields else ""
        return f"Invalid input{named}."[:ERROR_MESSAGE_MAX_LENGTH]
    detail = getattr(exc, "detail", None)
    text = str(detail) if isinstance(detail, ErrorDetail) else str(exc.default_detail)
    return text[:ERROR_MESSAGE_MAX_LENGTH]


# --- Retention ----------------------------------------------------------------------------------


def prune(now=None) -> dict[str, int]:
    """The daily clean-up: accepted rows older than 90 days are stripped to the hashes, the
    message link and the date (kept 12 months); every other workspace row goes after 90 days,
    platform rows after 30 days."""
    now = now or timezone.now()
    log_cutoff = now - LOG_RETENTION
    stripped = ApiRequest.objects.filter(
        outcome=ApiRequest.Outcome.ACCEPTED, stripped=False, created_at__lt=log_cutoff
    ).update(
        stripped=True,
        api_key=None,
        key_name="",
        key_prefix="",
        reference="",
        phone_masked="",
        template_name="",
        template_language="",
        template_category="",
        error_code="",
        error_message="",
        contact=None,
        ip="",
        new_ip=False,
        user_agent="",
        method="",
        path="",
        http_status=None,
        duration_ms=None,
        permission_at=None,
        updated_at=now,
    )
    deleted_log, _ = (
        ApiRequest.objects.filter(created_at__lt=log_cutoff)
        .exclude(outcome=ApiRequest.Outcome.ACCEPTED)
        .delete()
    )
    deleted_references, _ = ApiRequest.objects.filter(
        outcome=ApiRequest.Outcome.ACCEPTED, created_at__lt=now - REFERENCE_RETENTION
    ).delete()
    deleted_failures, _ = ApiAccessFailure.objects.filter(
        created_at__lt=now - FAILURE_RETENTION
    ).delete()
    return {
        "stripped": stripped,
        "deleted_log": deleted_log,
        "deleted_references": deleted_references,
        "deleted_failures": deleted_failures,
    }


# --- Dispatch -----------------------------------------------------------------------------------


def check_at_dispatch(message: Message) -> None:
    """Registered with ``apps.inbox.sending``, run just before the message goes to Meta:
    a cancelled key stops it, and the plan rule runs again with the template's category now
    (Meta may have re-categorised it since the request was accepted)."""
    row = (
        ApiRequest.objects.select_related("api_key")
        .filter(message_id=message.pk, outcome=ApiRequest.Outcome.ACCEPTED)
        .first()
    )
    if row is None:
        return
    if row.api_key is None or row.api_key.cancelled_at is not None:
        raise ApiKeyCancelled()
    template = message.template
    if template is None:
        return
    policy.check_category_at_dispatch(
        message.workspace,
        row.template_category,
        template.category,
        marketing_permission=row.marketing_permission,
    )
