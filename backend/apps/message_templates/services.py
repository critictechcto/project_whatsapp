"""Template lifecycle: local drafts, submission to Meta, sync, deletion, previews and the
``template`` object used to send a template message (wave 2)."""

import json
import logging
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.dispatch import Signal
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.inbox.models import MediaAsset
from apps.whatsapp.client import get_client
from apps.whatsapp.client.errors import GraphAPIError, InvalidParameterError, TemplateError
from apps.whatsapp.models import WhatsAppBusinessAccount
from common.commerce import RESERVED_REPLY_ID_MESSAGE, is_reserved_reply_id
from common.exceptions import Conflict, UpstreamUnavailable

from . import validators
from .models import MessageTemplate

logger = logging.getLogger(__name__)

Status = MessageTemplate.Status

EDITABLE_FIELDS = ("waba", "name", "language", "category", "components", "sample_media")
# Meta identifies a submitted template by these; changing them needs a new template.
IDENTITY_FIELDS = ("waba", "name", "language")


class TemplateNotEditable(Conflict):
    default_code = "template_not_editable"
    default_detail = "Only draft or rejected templates can be changed."


class TemplateNotSubmittable(Conflict):
    default_code = "template_not_submittable"
    default_detail = "Only draft or rejected templates can be submitted."


class TemplateNotApproved(Conflict):
    default_code = "template_not_approved"
    default_detail = "Only approved templates can be sent."


class ReservedReplyId(ValidationError):
    """A quick reply would come back with the reserved ``upc:`` prefix: a payload without the
    trusted flag, or a button text sent without a payload (400, ``button_params``). Reserved
    reply ids can only come from UpChatz's own messages."""


class MetaRequestFailed(APIException):
    status_code = 400
    default_code = "meta_request_failed"
    default_detail = "Meta rejected the request."


class WabaNotConnected(Conflict):
    default_code = "whatsapp_not_connected"
    default_detail = (
        "This WhatsApp Business Account is not connected. Reconnect it to manage templates."
    )


# Only these WABAs may call Meta; an empty token also means the customer must reconnect.
CONNECTED_WABA_STATUSES = (
    WhatsAppBusinessAccount.Status.ACTIVE,
    WhatsAppBusinessAccount.Status.RESTRICTED,
)


def is_connected(waba: WhatsAppBusinessAccount) -> bool:
    return waba.status in CONNECTED_WABA_STATUSES and bool(waba.access_token)


def client_for(waba: WhatsAppBusinessAccount):
    """Graph client for ``waba``; raises WabaNotConnected instead of calling Meta."""
    if not is_connected(waba):
        raise WabaNotConnected()
    return get_client(waba.access_token)


# --- Drafts -----------------------------------------------------------------------------------


def _check_waba(workspace, waba: WhatsAppBusinessAccount) -> None:
    if waba.workspace_id != workspace.pk:
        raise ValidationError(
            {"waba": ["The WhatsApp Business Account belongs to a different workspace."]}
        )


def _check_unique(template: MessageTemplate) -> None:
    clash = MessageTemplate.objects.filter(
        waba_id=template.waba_id, name=template.name, language=template.language
    ).exclude(pk=template.pk)
    if clash.exists():
        raise ValidationError(
            {"name": ["A template with this name and language already exists for this account."]}
        )


# --- Stored samples (see sample_files.py for the choices) ---------------------------------------

# Header format -> the file types a stored sample of it may have (the review sample types).
SAMPLE_MIME_TYPES: dict[str, tuple[str, ...]] = {
    "IMAGE": ("image/jpeg", "image/png"),
    "VIDEO": ("video/mp4",),
    "DOCUMENT": ("application/pdf",),
}

media_in_use = Signal()
"""Asks every app which stored files (inbox ``MediaAsset`` ids) it still refers to before a
clean-up deletes them. Sent with ``workspace_id`` and ``asset_ids`` (a frozenset of str); each
receiver returns the ids among them that it uses (campaigns, rules, flows and their versions,
store settings, sent messages). A receiver that fails stops the clean-up for that workspace."""


# A UUID in any form senders accept (``uuid.UUID(str(value))``): any case, with or without
# hyphens, in braces or after urn:uuid:. Longer hex runs may match too, which only keeps more files.
_UUID_TOKEN = re.compile(
    r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE
)


def _canonical_uuid(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def ids_mentioned(values: Iterable[Any], asset_ids: Iterable[str]) -> set[str]:
    """The ids found anywhere in ``values`` (JSON data), in any form a sender would accept. For
    ``media_in_use`` receivers: a conservative check that needs no knowledge of where in the data a
    file id is kept. Reads one value at a time and stops once every id is found."""
    wanted = {canonical for canonical in map(_canonical_uuid, asset_ids) if canonical}
    found: set[str] = set()
    for value in values:
        if found == wanted:
            break
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        for token in _UUID_TOKEN.findall(text):
            canonical = _canonical_uuid(token)
            if canonical in wanted:
                found.add(canonical)
    return found


def media_ids_in_use(workspace_id, asset_ids: Iterable[str]) -> set[str] | None:
    """The ids among ``asset_ids`` that a template links or any app uses; None if a check failed."""
    ids = frozenset(str(asset_id) for asset_id in asset_ids)
    in_use = {
        str(pk)
        for pk in MessageTemplate.objects.filter(
            workspace_id=workspace_id, sample_media_id__in=ids
        ).values_list("sample_media_id", flat=True)
    }
    responses = media_in_use.send_robust(
        sender=MessageTemplate, workspace_id=workspace_id, asset_ids=ids
    )
    for receiver, result in responses:
        if isinstance(result, Exception):
            logger.warning(
                "Media use check %s failed for workspace %s",
                receiver,
                workspace_id,
                exc_info=result,
            )
            return None
        in_use |= {str(asset_id) for asset_id in result or ()}
    return in_use


def header_format_of(components: Any) -> str | None:
    """The header's format (``IMAGE``, ``TEXT``...), or None without a header."""
    for component in components if isinstance(components, list) else ():
        if isinstance(component, Mapping) and str(component.get("type", "")).upper() == "HEADER":
            return str(component.get("format", "")).upper() or "TEXT"
    return None


def sample_fits(template: MessageTemplate, asset) -> bool:
    """Whether ``asset`` can be the stored sample of ``template``'s header."""
    allowed = SAMPLE_MIME_TYPES.get(header_format_of(template.components) or "", ())
    return asset.workspace_id == template.workspace_id and asset.mime_type in allowed


def _set_sample(template: MessageTemplate, sample, *, given: bool) -> None:
    """Link a chosen sample after checking it, or unlink one that no longer fits the header.
    Never deletes a file (others may send it)."""
    if given:
        if sample is not None and header_format_of(template.components) in SAMPLE_MIME_TYPES:
            if sample.workspace_id != template.workspace_id:
                raise ValidationError(
                    {"sample_media_id": ["The file belongs to a different workspace."]}
                )
            if not sample_fits(template, sample):
                raise ValidationError(
                    {"sample_media_id": ["This file doesn't fit the header's type."]}
                )
            template.sample_media = sample
        else:
            template.sample_media = None
    elif template.sample_media_id and not sample_fits(template, template.sample_media):
        template.sample_media = None


NAME_LANGUAGE_CONSTRAINT = "message_templates_unique_waba_name_language"


def _lock_sample(template: MessageTemplate) -> None:
    """Inside the save's transaction: lock the linked file's row, so the clean-up can't delete it
    while it is being linked; a file deleted meanwhile (or not in the workspace) is unlinked."""
    if not template.sample_media_id:
        return
    locked = (
        MediaAsset.objects.select_for_update()
        .filter(pk=template.sample_media_id, workspace_id=template.workspace_id)
        .first()
    )
    template.sample_media = locked


def _save(template: MessageTemplate) -> MessageTemplate:
    try:
        # The sample link is checked by _lock_sample inside the save's transaction: a file
        # deleted since it was chosen unlinks there instead of failing here.
        template.full_clean(
            exclude=["components", "sample_media"],
            validate_unique=False,
            validate_constraints=False,
        )
    except DjangoValidationError as exc:
        raise ValidationError(exc.message_dict) from exc
    _check_unique(template)
    try:
        with transaction.atomic():
            _lock_sample(template)
            template.save()
    except IntegrityError as exc:
        if NAME_LANGUAGE_CONSTRAINT not in str(exc):
            raise
        raise ValidationError(
            {"name": ["A template with this name and language already exists for this account."]}
        ) from exc
    return template


def create_draft(
    *,
    workspace,
    waba: WhatsAppBusinessAccount,
    name: str,
    language: str,
    category: str,
    components: list[dict[str, Any]],
    created_by=None,
    sample_media=None,
) -> MessageTemplate:
    """Validate and store a local DRAFT; nothing is sent to Meta."""
    _check_waba(workspace, waba)
    validators.validate_template(
        name=name, language=language, category=category, components=components
    )
    template = MessageTemplate(
        workspace=workspace,
        waba=waba,
        name=name,
        language=language,
        category=category,
        components=components,
        status=Status.DRAFT,
        created_by=created_by,
    )
    _set_sample(template, sample_media, given=sample_media is not None)
    return _save(template)


def update_template(template: MessageTemplate, **changes: Any) -> MessageTemplate:
    """Edit a DRAFT or REJECTED template. Submitted templates keep their waba, name and language."""
    if not template.is_editable:
        raise TemplateNotEditable()
    unknown = set(changes) - set(EDITABLE_FIELDS)
    if unknown:
        raise ValidationError({field: ["This field cannot be changed."] for field in unknown})
    if template.meta_template_id:
        locked = [
            field
            for field in IDENTITY_FIELDS
            if field in changes and changes[field] != getattr(template, field)
        ]
        if locked:
            raise ValidationError(
                {field: ["Cannot be changed after the template was submitted."] for field in locked}
            )
    if "waba" in changes:
        _check_waba(template.workspace, changes["waba"])
    given = "sample_media" in changes
    sample = changes.pop("sample_media", None)
    for field, value in changes.items():
        setattr(template, field, value)
    _set_sample(template, sample, given=given)
    validators.validate_template(
        name=template.name,
        language=template.language,
        category=template.category,
        components=template.components,
    )
    return _save(template)


# --- Meta calls -------------------------------------------------------------------------------


def _raise_for_graph_error(exc: GraphAPIError) -> None:
    message = exc.message or "Meta rejected the request."
    if exc.details:
        message = f"{message} {exc.details}"
    if isinstance(exc, TemplateError | InvalidParameterError):
        raise ValidationError({"meta": [message]}) from exc
    if exc.retryable:
        raise UpstreamUnavailable() from exc
    raise MetaRequestFailed(message) from exc


def submit(template: MessageTemplate) -> MessageTemplate:
    """Send a DRAFT or REJECTED template to Meta for review."""
    with transaction.atomic():
        template = (
            MessageTemplate.objects.select_for_update().select_related("waba").get(pk=template.pk)
        )
        if not template.is_editable:
            raise TemplateNotSubmittable()
        validators.validate_template(
            name=template.name,
            language=template.language,
            category=template.category,
            components=template.components,
        )
        validators.check_media_samples(template.components)
        payload = {
            "name": template.name,
            "language": template.language,
            "category": template.category,
            "components": template.components,
        }
        client = client_for(template.waba)
        try:
            response = client.create_template(template.waba.waba_id, payload)
        except GraphAPIError as exc:
            logger.info("Template %s submission failed: %s", template.pk, exc)
            _raise_for_graph_error(exc)

        template.meta_template_id = str(response["id"])
        template.status = _status(response.get("status"), default=Status.PENDING)
        if response.get("category") in MessageTemplate.Category.values:
            template.category = response["category"]
        template.rejected_reason = ""
        template.submitted_at = timezone.now()
        template.save(
            update_fields=[
                "meta_template_id",
                "status",
                "category",
                "rejected_reason",
                "submitted_at",
                "updated_at",
            ]
        )
    return template


def delete(template: MessageTemplate) -> None:
    """Delete at Meta (when submitted and not already gone), then locally."""
    if template.meta_template_id and template.status != Status.DELETED:
        client = client_for(template.waba)
        try:
            client.delete_template(
                template.waba.waba_id, name=template.name, template_id=template.meta_template_id
            )
        except GraphAPIError as exc:
            logger.info("Template %s deletion failed: %s", template.pk, exc)
            _raise_for_graph_error(exc)
    template.delete()


@dataclass(frozen=True, slots=True)
class SyncResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0


def _status(value: Any, *, default: str) -> str:
    value = str(value or "").upper()
    return value if value in Status.values else default


def _quality(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("score")
    value = str(value or "").upper()
    values = MessageTemplate.QualityScore.values
    return value if value in values else MessageTemplate.QualityScore.UNKNOWN


def normalize_reason(reason: Any) -> str:
    reason = str(reason or "").strip()
    return "" if reason.upper() == "NONE" else reason[:255]


def sync_waba(waba: WhatsAppBusinessAccount, *, page_size: int = 100) -> SyncResult:
    """Mirror every template Meta holds for ``waba``.

    Upserts by Meta id, falling back to (waba, name, language). Local templates with a Meta id
    that Meta no longer returns are marked DELETED. Graph errors propagate (the task retries);
    WabaNotConnected is raised before any call for accounts that must reconnect.
    """
    client = client_for(waba)
    now = timezone.now()
    seen: set[str] = set()
    created = updated = 0
    after: str | None = None

    while True:
        page = client.list_templates(waba.waba_id, after=after, limit=page_size)
        for item in page.get("data") or []:
            if not isinstance(item, Mapping) or not item.get("id"):
                continue
            meta_id = str(item["id"])
            if meta_id in seen:
                continue
            seen.add(meta_id)
            was_created = _upsert_from_meta(waba, meta_id, item, now)
            if was_created is None:
                continue
            created += was_created
            updated += not was_created
        paging = page.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not after:
            break

    deleted = (
        MessageTemplate.objects.filter(waba=waba)
        .exclude(meta_template_id="")
        .exclude(meta_template_id__in=seen)
        .exclude(status=Status.DELETED)
        .update(status=Status.DELETED, last_synced_at=now, updated_at=now)
    )
    return SyncResult(created=created, updated=updated, deleted=deleted)


def _upsert_from_meta(
    waba: WhatsAppBusinessAccount, meta_id: str, item: Mapping[str, Any], now
) -> bool | None:
    """Create or update one template from Meta's JSON. Returns True if created, None if
    skipped."""
    name = str(item.get("name") or "")
    language = str(item.get("language") or "")
    template = MessageTemplate.objects.filter(waba=waba, meta_template_id=meta_id).first()
    if template is None:
        template = MessageTemplate.objects.filter(waba=waba, name=name, language=language).first()
        if template is not None and template.meta_template_id not in ("", meta_id):
            # Same name/language was recreated at Meta: take over the row.
            logger.info("Template %s now maps to Meta id %s", template.pk, meta_id)
    if template is None and MessageTemplate.objects.filter(meta_template_id=meta_id).exists():
        logger.warning("Meta template %s already belongs to another account; skipped", meta_id)
        return None

    is_new = template is None
    if is_new:
        template = MessageTemplate(workspace_id=waba.workspace_id, waba=waba)
    template.meta_template_id = meta_id
    template.name = name or template.name
    template.language = language or template.language
    template.status = _status(item.get("status"), default=template.status or Status.PENDING)
    if item.get("category"):
        template.category = str(item["category"]).upper()
    if "quality_score" in item:
        template.quality_score = _quality(item.get("quality_score"))
    template.rejected_reason = normalize_reason(item.get("rejected_reason"))
    if isinstance(item.get("components"), list):
        template.components = item["components"]
        # Meta never has our stored copy; keep it only while it still fits the header.
        _set_sample(template, None, given=False)
    template.last_synced_at = now
    template.save()
    return is_new


# --- Rendering and sending --------------------------------------------------------------------


def _components_by_type(template: MessageTemplate) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for component in template.components or []:
        if isinstance(component, Mapping) and isinstance(component.get("type"), str):
            result.setdefault(component["type"].upper(), component)
    return result


def _buttons(components: Mapping[str, Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    buttons = (components.get("BUTTONS") or {}).get("buttons")
    return [b for b in buttons if isinstance(b, Mapping)] if isinstance(buttons, list) else []


def _is_authentication(template: MessageTemplate) -> bool:
    return template.category == MessageTemplate.Category.AUTHENTICATION


# Template kinds Meta offers that UpChatz can't send (yet). Synced from Meta, they keep Meta's
# components as they are: a CAROUSEL or LIMITED_TIME_OFFER component, or MPM, SPM or CATALOG
# buttons. Each needs send parameters we don't build: carousel cards, the offer's expiry time,
# product sections or a product, and a connected catalog.
UNSUPPORTED_COMPONENTS = {
    "CAROUSEL": "Carousel templates can't be sent from UpChatz yet.",
    "LIMITED_TIME_OFFER": "Limited-time offer templates can't be sent from UpChatz yet.",
}
UNSUPPORTED_BUTTONS = {
    "MPM": "Multi-product templates can't be sent from UpChatz yet.",
    "SPM": "Product templates can't be sent from UpChatz yet.",
    "CATALOG": "Catalog templates can't be sent from UpChatz yet.",
}
SENDABLE_HEADER_FORMATS = ("TEXT", "IMAGE", "VIDEO", "DOCUMENT")
LOCATION_HEADER_PROBLEM = "Templates with a location header can't be sent from UpChatz yet."


def send_problem(template: MessageTemplate) -> str | None:
    """Why ``template`` can't be sent from UpChatz, whatever its status, or None when it can.

    The one check every sender uses (campaigns, the inbox, rules, flows and the store), at save
    and again at send. The dashboard's ``templateSendProblem`` mirrors it."""
    for component in template.components or ():
        if not isinstance(component, Mapping):
            continue
        kind = str(component.get("type", "")).upper()
        if kind in UNSUPPORTED_COMPONENTS:
            return UNSUPPORTED_COMPONENTS[kind]
        if kind == "HEADER" and not _is_authentication(template):
            header_format = str(component.get("format") or validators.TEXT_HEADER).upper()
            if header_format == "LOCATION":
                return LOCATION_HEADER_PROBLEM
            if header_format not in SENDABLE_HEADER_FORMATS:
                return (
                    f"Templates with a {header_format.lower()} header can't be sent from "
                    "UpChatz yet."
                )
        if kind == "BUTTONS":
            for button in _buttons({"BUTTONS": component}):
                button_type = str(button.get("type", "")).upper()
                if button_type in UNSUPPORTED_BUTTONS:
                    return UNSUPPORTED_BUTTONS[button_type]
    return None


def copy_code_index(template: MessageTemplate) -> int | None:
    """The index of the template's copy-code (offer code) button, or None without one."""
    for index, button in enumerate(_buttons(_components_by_type(template))):
        if str(button.get("type", "")).upper() == "COPY_CODE":
            return index
    return None


def _substitute(text: str, values: Sequence[str], samples: Sequence[str]) -> str:
    def replace(match):
        inner = match.group(1)
        if not inner.isdigit():
            return match.group(0)
        index = int(inner) - 1
        if 0 <= index < len(values):
            return str(values[index])
        if 0 <= index < len(samples):
            return str(samples[index])
        return match.group(0)

    return validators.PLACEHOLDER_RE.sub(replace, text)


def _samples(component: Mapping[str, Any], key: str) -> list[str]:
    example = component.get("example")
    values = example.get(key) if isinstance(example, Mapping) else None
    if key == "body_text" and isinstance(values, list) and values and isinstance(values[0], list):
        values = values[0]
    return [str(v) for v in values] if isinstance(values, list) else []


def _authentication_body(body: Mapping[str, Any]) -> str:
    text = body.get("text")
    if isinstance(text, str) and text:
        return text
    text = "*{{1}}* is your verification code."
    if body.get("add_security_recommendation"):
        text += " For your security, do not share this code."
    return text


def render_preview(
    template: MessageTemplate,
    variables: Sequence[str] = (),
    *,
    header_variables: Sequence[str] = (),
) -> dict[str, Any]:
    """Rendered header, body, footer text and buttons.

    ``variables`` fill the body's ``{{n}}`` in order and ``header_variables`` a text header's.
    Missing values fall back to the template's example values, then stay as ``{{n}}``.
    """
    components = _components_by_type(template)
    body = components.get("BODY") or {}
    body_text = (
        _authentication_body(body) if _is_authentication(template) else str(body.get("text", ""))
    )
    if len(variables) > validators.variable_count(body_text):
        raise ValidationError(
            {
                "variables": [
                    f"The body has {validators.variable_count(body_text)} variable(s) but "
                    f"{len(variables)} value(s) were given."
                ]
            }
        )

    header_payload: dict[str, Any] | None = None
    header = components.get("HEADER")
    if header is not None:
        header_format = str(header.get("format", "")).upper()
        header_text = header.get("text") if header_format == validators.TEXT_HEADER else None
        if isinstance(header_text, str):
            header_text = _substitute(
                header_text, header_variables, _samples(header, "header_text")
            )
        header_payload = {"format": header_format, "text": header_text}

    footer_text: str | None = None
    footer = components.get("FOOTER")
    if footer is not None:
        if _is_authentication(template) and footer.get("code_expiration_minutes"):
            footer_text = f"This code expires in {footer['code_expiration_minutes']} minutes."
        elif isinstance(footer.get("text"), str):
            footer_text = footer["text"]

    buttons = []
    for button in _buttons(components):
        button_type = str(button.get("type", "")).upper()
        rendered: dict[str, Any] = {"type": button_type, "text": button.get("text") or ""}
        if button_type == "URL":
            rendered["url"] = _preview_url(button)
        elif button_type == "PHONE_NUMBER":
            rendered["phone_number"] = button.get("phone_number", "")
        elif button_type == "COPY_CODE":
            rendered["text"] = rendered["text"] or "Copy offer code"
        elif button_type == "OTP":
            rendered["text"] = rendered["text"] or "Copy code"
        buttons.append(rendered)

    return {
        "header": header_payload,
        "body": _substitute(body_text, variables, _samples(body, "body_text")),
        "footer": footer_text,
        "buttons": buttons,
    }


def _preview_url(button: Mapping[str, Any]) -> str:
    """A URL button's link; Meta's example for a variable URL is the full sample URL."""
    url = str(button.get("url", ""))
    example = button.get("example")
    sample = example[0] if isinstance(example, list) and example else example
    if "{{1}}" not in url or not isinstance(sample, str) or not sample:
        return url
    prefix = url.split("{{1}}", 1)[0]
    return sample if sample.startswith(prefix) else url.replace("{{1}}", sample)


def _text_parameters(values: Sequence[str]) -> list[dict[str, str]]:
    return [{"type": "text", "text": str(value)} for value in values]


def build_send_components(
    template: MessageTemplate,
    *,
    body_params: Sequence[str] = (),
    header_param: str | Mapping[str, Any] | None = None,
    button_params: Mapping[int, str] | None = None,
    allow_reserved_reply_ids: bool = False,
) -> dict[str, Any]:
    """The Cloud API ``template`` object for sending ``template``.

    - ``body_params``: one string per body variable, in order. AUTHENTICATION templates take one:
      the code.
    - ``header_param``: a string for a TEXT header with a variable, or the media object for
      IMAGE/VIDEO/DOCUMENT (``{"id": media_id}`` or ``{"link": url}``, optional ``filename``)
      and LOCATION (``{"latitude", "longitude", "name"?, "address"?}``) headers.
    - ``button_params``: by button index; required for URL buttons with a variable (the URL
      suffix), COPY_CODE buttons (the coupon code) and OTP buttons (the code, defaults to the
      body code); optional for QUICK_REPLY buttons (the payload returned on tap).
    - ``allow_reserved_reply_ids``: only UpChatz's own senders pass True. Without it a
      QUICK_REPLY payload starting with ``upc:`` raises :class:`ReservedReplyId`, because
      reserved reply ids can only come from UpChatz's own messages. A QUICK_REPLY button sent
      without a payload whose text starts with ``upc:`` raises it either way.
    """
    if template.status != Status.APPROVED:
        raise TemplateNotApproved(
            f"Template {template.name} ({template.language}) is {template.status.lower()}; "
            "only approved templates can be sent."
        )
    if problem := send_problem(template):
        raise ValidationError({"template_id": [problem]})
    components = _components_by_type(template)
    button_params = dict(button_params or {})
    errors: dict[str, list[str]] = {}
    send_components: list[dict[str, Any]] = []

    header = components.get("HEADER")
    if header is not None and not _is_authentication(template):
        header_component = _header_parameters(header, header_param, errors)
        if header_component:
            send_components.append(header_component)
    elif header_param is not None:
        errors["header_param"] = ["This template has no header variable."]

    body = components.get("BODY") or {}
    expected = 1 if _is_authentication(template) else validators.variable_count(body.get("text"))
    if len(body_params) != expected:
        errors["body_params"] = [f"The body needs {expected} parameter(s), got {len(body_params)}."]
    elif expected:
        send_components.append({"type": "body", "parameters": _text_parameters(body_params)})

    buttons = _buttons(components)
    reserved = [
        f"Button {index}: {RESERVED_REPLY_ID_MESSAGE}"
        for index, button in enumerate(buttons)
        if _reserved_quick_reply(index, button, button_params, allow_reserved_reply_ids)
    ]
    if reserved:
        raise ReservedReplyId({"button_params": reserved})
    for index in button_params:
        if not isinstance(index, int) or not 0 <= index < len(buttons):
            errors.setdefault("button_params", []).append(f"There is no button at index {index}.")
    for index, button in enumerate(buttons):
        button_component = _button_parameters(index, button, button_params, body_params, errors)
        if button_component:
            send_components.append(button_component)

    if errors:
        raise ValidationError(errors)
    return {
        "name": template.name,
        "language": {"code": template.language},
        "components": send_components,
    }


MISSING_HEADER_FILE = {
    "IMAGE": "This template's header needs a picture. Add one before sending.",
    "VIDEO": "This template's header needs a video. Add one before sending.",
    "DOCUMENT": "This template's header needs a document. Add one before sending.",
}


def _header_parameters(
    header: Mapping[str, Any], header_param: Any, errors: dict[str, list[str]]
) -> dict[str, Any] | None:
    header_format = str(header.get("format", "")).upper()
    if header_format == validators.TEXT_HEADER:
        needs_param = validators.variable_count(header.get("text")) > 0
        if not needs_param:
            if header_param is not None:
                errors["header_param"] = ["This template's header has no variable."]
            return None
        if not isinstance(header_param, str) or not header_param:
            errors["header_param"] = ["The header needs one text parameter."]
            return None
        return {"type": "header", "parameters": _text_parameters([header_param])}

    kind = header_format.lower()
    if not isinstance(header_param, Mapping) or not header_param:
        if header_format == "LOCATION":
            errors["header_param"] = ["The location header needs latitude and longitude."]
        else:
            errors["header_param"] = [MISSING_HEADER_FILE[header_format]]
        return None
    if header_format == "LOCATION":
        if "latitude" not in header_param or "longitude" not in header_param:
            errors["header_param"] = ["The location header needs latitude and longitude."]
            return None
    elif not (header_param.get("id") or header_param.get("link")):
        errors["header_param"] = [MISSING_HEADER_FILE.get(header_format, "Add the header file.")]
        return None
    return {"type": "header", "parameters": [{"type": kind, kind: dict(header_param)}]}


def _reserved_quick_reply(
    index: int, button: Mapping[str, Any], button_params: Mapping[int, str], allowed: bool
) -> bool:
    """Whether a QUICK_REPLY button would come back with a reserved reply id: its payload, or,
    without one, its text (which Meta may return as the payload). Only the payload is exempt when
    UpChatz's own sender passes ``allow_reserved_reply_ids``."""
    if str(button.get("type", "")).upper() != "QUICK_REPLY":
        return False
    payload = button_params.get(index)
    if payload is not None and str(payload).strip():
        return not allowed and is_reserved_reply_id(payload)
    return is_reserved_reply_id(button.get("text"))


def _button_parameters(
    index: int,
    button: Mapping[str, Any],
    button_params: Mapping[int, str],
    body_params: Sequence[str],
    errors: dict[str, list[str]],
) -> dict[str, Any] | None:
    button_type = str(button.get("type", "")).upper()
    value = button_params.get(index)

    def component(sub_type: str, parameter: dict[str, str]) -> dict[str, Any]:
        return {
            "type": "button",
            "sub_type": sub_type,
            "index": str(index),
            "parameters": [parameter],
        }

    def require(message: str) -> None:
        errors.setdefault("button_params", []).append(f"Button {index}: {message}")

    if button_type == "URL":
        if validators.variable_count(button.get("url")) == 0:
            if value is not None:
                require("this URL has no variable.")
            return None
        if not value:
            require("the URL needs a text parameter for its variable.")
            return None
        return component("url", {"type": "text", "text": str(value)})
    if button_type == "COPY_CODE":
        if not value:
            require("the copy code button needs a coupon code.")
            return None
        if problem := validators.coupon_code_error(str(value)):
            require(problem)
            return None
        return component("copy_code", {"type": "coupon_code", "coupon_code": str(value)})
    if button_type == "OTP":
        code = value or (body_params[0] if body_params else None)
        if not code:
            require("the OTP button needs the code.")
            return None
        return component("url", {"type": "text", "text": str(code)})
    if button_type == "QUICK_REPLY":
        if value is None:
            return None
        return component("quick_reply", {"type": "payload", "payload": str(value)})
    if value is not None:
        require(f"{button_type} buttons take no parameters.")
    return None
