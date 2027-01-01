"""The public send request: checks, then one transaction that reserves the reference, saves the
contact, records consent and queues the template through ``apps.inbox.sending``.

docs/contracts/developer-api.md, "POST messages/". A refused request is logged but never
reserves its reference, so the client can fix it and retry with the same reference.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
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
from .models import ApiKey, ApiRequest

IDEMPOTENCY_PREFIX = "developer-api:"
# Refused requests are kept this long for the activity list (accepted ones are kept).
REFUSED_RETENTION = timedelta(days=90)
ERROR_MESSAGE_MAX_LENGTH = 500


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


@dataclass
class Attempt:
    """What is known about a request so far; a refusal is logged from it."""

    api_key: ApiKey
    reference: str = ""
    body_hash: str = ""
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


def body_hash(data: dict[str, Any]) -> str:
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
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def start(api_key: ApiKey, raw: Any) -> Attempt:
    """An attempt with the fields that can be read from the raw body (for the refusal log)."""
    attempt = Attempt(api_key=api_key)
    if isinstance(raw, dict):
        reference = raw.get("reference")
        if isinstance(reference, str) and 0 < len(reference) <= 100:
            attempt.reference = reference
        template = raw.get("template")
        if isinstance(template, str):
            attempt.template_name = template[:512]
        language = raw.get("language")
        if isinstance(language, str):
            attempt.template_language = language[:16]
    return attempt


def submit(attempt: Attempt, data: dict[str, Any]) -> Result:
    """Run every check, then accept the request (or replay the accepted one)."""
    api_key = attempt.api_key
    workspace = api_key.workspace
    attempt.data = data
    attempt.reference = data["reference"]
    attempt.phone = data["phone"]
    attempt.template_name = data["template"]
    attempt.template_language = data.get("language") or ""
    attempt.marketing_permission = bool(data.get("marketing_permission"))
    attempt.body_hash = body_hash(data)

    existing = _accepted(workspace, attempt.reference)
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
                workspace=workspace,
                api_key=api_key,
                key_name=api_key.name,
                reference=attempt.reference,
                body_hash=attempt.body_hash,
                outcome=ApiRequest.Outcome.ACCEPTED,
                phone_e164=attempt.phone,
                template_name=template.name,
                template_language=template.language,
                template_category=template.category,
                marketing_permission=attempt.marketing_permission,
                permission_at=now,
            )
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
                idempotency_key=f"{IDEMPOTENCY_PREFIX}{attempt.reference}",
            )
            row.contact = contact
            row.message = message
            row.save(update_fields=["contact", "message", "updated_at"])
    except IntegrityError:
        existing = _accepted(workspace, attempt.reference)
        if existing is None:
            raise
        return _replay(existing, attempt)
    return Result(request=row, replayed=False)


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


def _accepted(workspace, reference: str) -> ApiRequest | None:
    return (
        ApiRequest.objects.select_related("message")
        .filter(workspace=workspace, reference=reference, outcome=ApiRequest.Outcome.ACCEPTED)
        .first()
    )


def _replay(existing: ApiRequest, attempt: Attempt) -> Result:
    if existing.body_hash != attempt.body_hash:
        raise ReferenceConflict()
    return Result(request=existing, replayed=True)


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


# --- Refusals -----------------------------------------------------------------------------------


def error_code(exc: exceptions.APIException) -> str:
    if isinstance(exc, exceptions.ValidationError):
        return "invalid"
    detail = getattr(exc, "detail", None)
    if isinstance(detail, ErrorDetail) and detail.code:
        return str(detail.code)
    return str(getattr(exc, "default_code", "error"))


def error_message(exc: exceptions.APIException) -> str:
    if isinstance(exc, exceptions.ValidationError):
        fields = sorted(exc.detail) if isinstance(exc.detail, dict) else []
        named = f": {', '.join(str(name) for name in fields)}" if fields else ""
        return f"Invalid input{named}."
    detail = getattr(exc, "detail", None)
    text = str(detail) if isinstance(detail, ErrorDetail) else str(exc.default_detail)
    return text[:ERROR_MESSAGE_MAX_LENGTH]


def log_refusal(attempt: Attempt, exc: exceptions.APIException) -> ApiRequest:
    api_key = attempt.api_key
    return ApiRequest.objects.create(
        workspace_id=api_key.workspace_id,
        api_key=api_key,
        key_name=api_key.name,
        reference=attempt.reference,
        body_hash=attempt.body_hash,
        outcome=ApiRequest.Outcome.REFUSED,
        error_code=error_code(exc)[:64],
        error_message=error_message(exc),
        phone_e164=attempt.phone,
        template_name=attempt.template_name,
        template_language=attempt.template_language,
        template_category=attempt.template_category,
        marketing_permission=attempt.marketing_permission,
    )


def prune_refused(now=None) -> int:
    cutoff = (now or timezone.now()) - REFUSED_RETENTION
    deleted, _ = ApiRequest.objects.filter(
        outcome=ApiRequest.Outcome.REFUSED, created_at__lt=cutoff
    ).delete()
    return deleted


# --- Dispatch -----------------------------------------------------------------------------------


def check_at_dispatch(message: Message) -> None:
    """Registered with ``apps.inbox.sending``: the plan rule again, with the template's category
    at dispatch (Meta may have re-categorised it since the request was accepted)."""
    template = message.template
    if template is None:
        return
    row = (
        ApiRequest.objects.filter(message_id=message.pk, outcome=ApiRequest.Outcome.ACCEPTED)
        .only("template_category", "marketing_permission")
        .first()
    )
    if row is None:
        return
    policy.check_category_at_dispatch(
        message.workspace,
        row.template_category,
        template.category,
        marketing_permission=row.marketing_permission,
    )
