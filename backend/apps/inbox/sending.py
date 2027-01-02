"""Send WhatsApp messages from any app (inbox API, campaigns, automations).

:func:`send_message` runs the policy checks synchronously, stores a ``queued`` Message and, on
commit, enqueues ``inbox.dispatch_message``, which re-checks policy before calling Meta.

Policy errors subclass :class:`SendPolicyError` (a 409 ``common.exceptions.Conflict``):

- ``trial_required``: the workspace's subscription is ``awaiting_payment`` (trial or plan not paid
  yet); nothing is stored, and messages queued earlier fail at dispatch instead of being sent.
- ``plan_ended``: access has ended (``halted``, ``cancelled`` or ``expired``; billing-paid-trial.md,
  "When access ends"). Same as above, and a message queued before access ended is never sent,
  even once a plan is active again (it fails with "Not sent: your plan had ended"). The one
  exception is :class:`OrderUpdate`: a system update to a buyer about an order placed before
  access ended (only ``apps.orders.buyer`` passes it).
- ``whatsapp_not_connected``: no default number, or the number's WABA must reconnect.
- ``phone_number_not_registered``: the number is not registered for the Cloud API.
- ``contact_opted_out``: the contact opted out. Templates are always blocked; free-form replies
  are allowed only after the customer wrote again following the opt-out.
- ``outside_service_window``: free-form message more than 24h after the customer's last message.
- ``marketing_opt_in_required``: MARKETING templates need a recorded opt-in.
- ``template_not_approved``: only APPROVED templates can be sent.
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing import entitlements
from apps.contacts.models import Contact
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.models import PhoneNumber
from common.exceptions import Conflict

from . import limiter, services
from .models import Conversation, MediaAsset, Message

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024


# --- Content ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TextContent:
    body: str
    preview_url: bool = False


@dataclass(frozen=True, slots=True)
class TemplateContent:
    """A template message. For an IMAGE, VIDEO or DOCUMENT header, pass either ``header_media``
    (an uploaded :class:`MediaAsset`; it is uploaded to the sending number at dispatch and Meta's
    media id is reused for 25 days) or ``header_param`` with a public ``{"link"}`` (kept for
    stored campaign mappings and API payloads)."""

    template: MessageTemplate
    body_params: Sequence[str] = ()
    header_param: str | Mapping[str, Any] | None = None
    button_params: Mapping[int, str] | None = None
    header_media: MediaAsset | None = None


@dataclass(frozen=True, slots=True)
class MediaContent:
    asset: MediaAsset
    caption: str = ""


@dataclass(frozen=True, slots=True)
class InteractiveContent:
    """A raw Cloud API ``interactive`` object; ``summary`` is the text shown in the inbox.

    Build these with the helpers in :mod:`apps.inbox.interactive`, which enforce Meta's limits.
    Interactive messages are session messages: outside the 24-hour window ``send_message``
    raises :class:`OutsideServiceWindow`.
    """

    interactive: Mapping[str, Any]
    summary: str


Content = TextContent | TemplateContent | MediaContent | InteractiveContent


@dataclass(frozen=True, slots=True)
class OrderUpdate:
    """Marks a system-generated update to a buyer about one order: the only message that may
    still be sent after the workspace's access ended, and only for an order placed before that
    (billing-paid-trial.md, "When access ends"). Only ``apps.orders.buyer`` passes it, for the
    messages listed there; :func:`send_message` refuses it with any source but ``commerce`` or
    with an agent (``sent_by``), so an inbox reply or an API send can never use it."""

    # When the order was placed; None for an order still in checkout (never exempt).
    order_placed_at: datetime | None


# --- Errors -------------------------------------------------------------------------------------


class SendPolicyError(Conflict):
    default_code = "send_not_allowed"
    default_detail = "This message cannot be sent."


class TrialRequired(SendPolicyError):
    """The workspace hasn't paid for its trial or a plan yet (status ``awaiting_payment``)."""

    default_code = "trial_required"
    default_detail = "Start your trial to send messages."


class PlanEnded(SendPolicyError):
    """Access has ended: the subscription is ``halted``, ``cancelled`` or ``expired``."""

    default_code = "plan_ended"
    default_detail = "Your plan has ended. Choose a plan to reply."


# Stored on a queued message that was stopped at dispatch because access had ended.
PLAN_ENDED_NOT_SENT = "Not sent: your plan had ended"


class WhatsAppNotConnected(SendPolicyError):
    default_code = "whatsapp_not_connected"
    default_detail = "Connect a WhatsApp number before sending messages."


class PhoneNumberNotRegistered(SendPolicyError):
    default_code = "phone_number_not_registered"
    default_detail = (
        "This WhatsApp number isn't registered for sending. An admin can register it again on the "
        "WhatsApp page, or contact UpChatz support."
    )


class OutsideServiceWindow(SendPolicyError):
    default_code = "outside_service_window"
    default_detail = (
        "More than 24 hours have passed since the customer's last message. "
        "Send an approved template instead."
    )


class ContactOptedOut(SendPolicyError):
    default_code = "contact_opted_out"
    default_detail = "This contact has opted out of messages from this business."


class MarketingOptInRequired(SendPolicyError):
    default_code = "marketing_opt_in_required"
    default_detail = "Marketing templates can only be sent to contacts who opted in."


class TemplateNotApproved(SendPolicyError, template_services.TemplateNotApproved):
    """Also a ``message_templates.services.TemplateNotApproved``."""

    default_code = "template_not_approved"
    default_detail = "Only approved templates can be sent."


# --- Public API ---------------------------------------------------------------------------------


def window_open(contact: Contact, phone_number: PhoneNumber) -> bool:
    """True while the 24-hour customer service window for ``(contact, phone_number)`` is open."""
    return Conversation.objects.filter(
        workspace_id=contact.workspace_id,
        contact=contact,
        phone_number=phone_number,
        service_window_expires_at__gt=timezone.now(),
    ).exists()


def dispatch_capacity(phone_number: PhoneNumber, seconds: float) -> float | None:
    """How many messages ``phone_number`` can send in the next ``seconds`` at its current rate
    (lower after Meta's 130429, see ``limiter``), minus what is already booked; None when there
    is no limit to go by. Bulk senders size their batches by it so they don't queue faster than
    the number sends."""
    return limiter.capacity(phone_number.phone_number_id, seconds)


def enqueue(message_ids: Iterable[UUID]) -> None:
    """Dispatch queued messages after the current transaction commits (immediately outside one).

    Messages that are no longer ``queued`` are skipped by the task.
    """
    from .tasks import dispatch_message

    for message_id in message_ids:
        transaction.on_commit(partial(dispatch_message.delay, str(message_id)), robust=True)


def send_message(
    *,
    workspace,
    contact: Contact,
    content: Content,
    conversation: Conversation | None = None,
    phone_number: PhoneNumber | None = None,
    reply_to_wamid: str | None = None,
    source: str,
    source_ref: str = "",
    sent_by=None,
    idempotency_key: str | None = None,
    dispatch: bool = True,
    order_update: OrderUpdate | None = None,
) -> Message:
    """Check policy, store a ``queued`` outbound Message and dispatch it on commit.

    The same ``idempotency_key`` in a workspace returns the existing Message without any checks.
    ``order_update`` is for ``apps.orders.buyer`` only (see :class:`OrderUpdate`).
    """
    if idempotency_key is not None:
        existing = _find_by_idempotency_key(workspace, idempotency_key)
        if existing is not None:
            return existing

    if source not in Message.Source.values or source == Message.Source.INBOUND:
        raise ValueError(f"Invalid outbound message source {source!r}.")
    if contact.workspace_id != workspace.pk:
        raise ValueError("The contact belongs to a different workspace.")
    if conversation is not None and (
        conversation.workspace_id != workspace.pk or conversation.contact_id != contact.pk
    ):
        raise ValueError("The conversation does not belong to this contact and workspace.")
    if order_update is not None and (source != Message.Source.COMMERCE or sent_by is not None):
        raise ValueError("Only a system message about an order (source commerce) is an update.")

    check_can_send(workspace, order_update=order_update)
    phone_number = _resolve_phone_number(workspace, conversation, phone_number)
    check_phone_number(phone_number)
    current = conversation or (
        Conversation.objects.filter(
            workspace=workspace, contact=contact, phone_number=phone_number
        ).first()
    )
    fields = _message_fields(workspace, content, phone_number)
    if isinstance(content, TemplateContent):
        check_template_policy(content.template, contact)
    else:
        check_session_policy(contact, current)

    if reply_to_wamid:
        fields["payload"]["context"] = {"message_id": reply_to_wamid}

    with transaction.atomic():
        if conversation is None:
            conversation, _ = services.get_or_create_conversation(
                workspace.pk, contact, phone_number
            )
        reply_to = (
            Message.objects.filter(workspace=workspace, wamid=reply_to_wamid).first()
            if reply_to_wamid
            else None
        )
        try:
            with transaction.atomic():
                message = Message.objects.create(
                    workspace=workspace,
                    conversation=conversation,
                    direction=Message.Direction.OUTBOUND,
                    status=Message.Status.QUEUED,
                    source=source,
                    source_ref=source_ref or "",
                    sent_by=sent_by,
                    idempotency_key=idempotency_key,
                    reply_to=reply_to,
                    reply_to_wamid=reply_to_wamid or "",
                    order_placed_at=order_update.order_placed_at if order_update else None,
                    **fields,
                )
        except IntegrityError:
            if idempotency_key is None:
                raise
            existing = _find_by_idempotency_key(workspace, idempotency_key)
            if existing is None:
                raise
            return existing
        now = timezone.now()
        Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now, updated_at=now)
        services.emit_message_recorded(message, conversation)
        if dispatch:
            enqueue([message.pk])
    return message


# --- Policy -------------------------------------------------------------------------------------


def check_can_send(workspace, *, order_update: OrderUpdate | None = None) -> None:
    """Raise :class:`TrialRequired` while the workspace's subscription awaits payment and
    :class:`PlanEnded` once its access has ended, except for an ``order_update`` about an order
    placed before access ended."""
    current = entitlements.get_entitlements(workspace)
    reason = current.send_block_reason
    if reason == entitlements.TRIAL_REQUIRED:
        raise TrialRequired()
    if reason == entitlements.PLAN_ENDED:
        placed_at = order_update.order_placed_at if order_update else None
        if not _placed_before(placed_at, current.access_ended_at):
            raise PlanEnded()


def _placed_before(order_placed_at: datetime | None, access_ended_at: datetime | None) -> bool:
    """An order placed before access ended (unknown either way: no)."""
    return (
        order_placed_at is not None
        and access_ended_at is not None
        and order_placed_at < access_ended_at
    )


def is_exempt_order_update(message: Message, access_ended_at: datetime | None) -> bool:
    """A stored message that is a system update about an order placed before access ended."""
    return (
        message.order_placed_at is not None
        and message.source == Message.Source.COMMERCE
        and message.sent_by_id is None
        and _placed_before(message.order_placed_at, access_ended_at)
    )


def check_stored_message(message: Message, state: entitlements.SendState) -> None:
    """The subscription check for a message stored earlier, against ``state``:

    - awaiting payment: :class:`TrialRequired`;
    - access ended: :class:`PlanEnded` ("Not sent: your plan had ended"), unless it is an exempt
      order update (:func:`is_exempt_order_update`);
    - access ended after the message was stored, even if a plan is active again: the same, so
      resubscribing never sends old queued messages.
    """
    reason = state.block_reason
    if reason == entitlements.TRIAL_REQUIRED:
        raise TrialRequired()
    if is_exempt_order_update(message, state.access_ended_at):
        return
    if reason == entitlements.PLAN_ENDED:
        raise PlanEnded(PLAN_ENDED_NOT_SENT)
    ended_at = state.access_ended_at
    if ended_at is not None and message.created_at < ended_at:
        raise PlanEnded(PLAN_ENDED_NOT_SENT)


def check_stored_message_locked(message: Message) -> None:
    """:func:`check_stored_message` against the subscription row read under a shared lock
    (``entitlements.locked_send_state``). Call inside ``transaction.atomic()`` and call Meta
    before leaving it: access can't end while the send is in progress, and once it has ended
    no later send passes."""
    check_stored_message(message, entitlements.locked_send_state(message.workspace))


def check_phone_number(phone_number: PhoneNumber) -> None:
    if not template_services.is_connected(phone_number.waba):
        raise WhatsAppNotConnected()
    registered = phone_number.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
    # Coexistence numbers (shared with the WhatsApp Business app) are never registered.
    if not (registered or phone_number.is_coexistence):
        raise PhoneNumberNotRegistered()


def check_template_policy(template: MessageTemplate | None, contact: Contact) -> None:
    if template is None or template.status != MessageTemplate.Status.APPROVED:
        raise TemplateNotApproved()
    if contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT:
        raise ContactOptedOut()
    if (
        template.category == MessageTemplate.Category.MARKETING
        and contact.marketing_opt_in_status != Contact.OptInStatus.OPTED_IN
    ):
        raise MarketingOptInRequired()


def check_session_policy(contact: Contact, conversation: Conversation | None) -> None:
    """Free-form (non-template) messages: consent first, then the service window."""
    if contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT and not _reengaged(
        contact, conversation
    ):
        raise ContactOptedOut()
    expires = conversation.service_window_expires_at if conversation else None
    if expires is None or expires <= timezone.now():
        raise OutsideServiceWindow()


def check_dispatch_policy(message: Message) -> None:
    """Re-run the checks for a stored message just before it is sent (state may have changed)."""
    conversation = message.conversation
    current = entitlements.get_entitlements(message.workspace)
    check_stored_message(
        message,
        entitlements.SendState(status=current.status, access_ended_at=current.access_ended_at),
    )
    check_phone_number(conversation.phone_number)
    if message.type == Message.Type.TEMPLATE:
        source_check = _DISPATCH_CHECKS.get(message.source)
        if source_check is not None:
            source_check(message)
        check_template_policy(message.template, conversation.contact)
    else:
        check_session_policy(conversation.contact, conversation)


# Extra checks at dispatch for template messages of one source, registered by the app that owns
# that source (the developer API re-applies its plan rule to a template Meta re-categorised after
# the request was accepted). A check raises a SendPolicyError to stop the message.
_DISPATCH_CHECKS: dict[str, Callable[[Message], None]] = {}


def register_dispatch_check(source: str, check: Callable[[Message], None]) -> None:
    """Run ``check(message)`` at dispatch for template messages from ``source``."""
    if source not in Message.Source.values or source == Message.Source.INBOUND:
        raise ValueError(f"Invalid outbound message source {source!r}.")
    _DISPATCH_CHECKS[source] = check


# --- Stopping queued messages (campaign pause and cancel) ---------------------------------------

# What a source's owner says about its queued messages (``StopRules.status``).
SEND = ""  # send as usual
HOLD = "hold"  # don't send now; send after it is released (a paused campaign)
STOP = "stop"  # never send (a cancelled campaign)


class StopRules:
    """How the app that owns a source stops its queued messages (campaigns: a paused campaign
    holds them, a cancelled one stops them). Registered with :func:`register_stop_rules`; only
    messages of that source are affected.

    - :meth:`stopped` is a subquery, correlated on the message row (``OuterRef``), that is true
      while the owner holds or stops the message. ``inbox.dispatch_message`` adds it to its claim
      (``queued`` -> ``sending``), so a Pause racing a send gives either one send or a hold.
    - :meth:`locked_status` locks the owner's row (``select_for_update``, inside the caller's
      transaction) and returns ``SEND``, ``HOLD`` or ``STOP``. The hold is written under that lock,
      and the owner's resume takes the same lock before it releases held messages
      (:func:`release_held`), so a hold can never be written after its release.
    - :meth:`statuses` reads many owners at once for the sweep's safety net.
    - ``stop_code``/``stop_detail`` are stored on a message that is stopped."""

    stop_code = "stopped"
    stop_detail = "Not sent."

    def stopped(self):  # pragma: no cover - interface
        raise NotImplementedError

    def status(self, message: Message) -> str:  # pragma: no cover - interface
        """The owner's status for ``message`` without a lock (``SEND``, ``HOLD`` or ``STOP``)."""
        raise NotImplementedError

    def locked_status(self, message: Message) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def statuses(self, refs: Iterable[tuple[Any, str]]) -> dict[tuple[Any, str], str]:
        raise NotImplementedError  # pragma: no cover - interface


_STOP_RULES: dict[str, StopRules] = {}


def register_stop_rules(source: str, rules: StopRules) -> None:
    if source not in Message.Source.values or source == Message.Source.INBOUND:
        raise ValueError(f"Invalid outbound message source {source!r}.")
    _STOP_RULES[source] = rules


def stop_rules(source: str) -> StopRules | None:
    return _STOP_RULES.get(source)


def all_stop_rules() -> dict[str, StopRules]:
    return dict(_STOP_RULES)


def release_held(*, workspace_id, source: str, source_ref: str) -> int:
    """Send again the messages of ``source_ref`` that were held (its campaign resumed). Call
    inside the transaction that resumes it, holding the owner's row lock. Releases each held
    message exactly once; returns how many."""
    from .holds import release_held as release

    return release(workspace_id=workspace_id, source=source, source_ref=source_ref)


def stop_queued(message_ids: Iterable[UUID], *, code: str, detail: str) -> list[UUID]:
    """Fail the ones of ``message_ids`` that are still queued (not handed to Meta) with
    ``code`` (its campaign was cancelled); returns their ids. Messages being sent finish."""
    from .holds import stop_queued as stop

    return stop(message_ids, code=code, detail=detail)


def _reengaged(contact: Contact, conversation: Conversation | None) -> bool:
    """The customer wrote to this number after opting out."""
    if conversation is None or conversation.last_inbound_at is None:
        return False
    return contact.opted_out_at is None or conversation.last_inbound_at > contact.opted_out_at


# --- Helpers ------------------------------------------------------------------------------------


def _find_by_idempotency_key(workspace, key: str) -> Message | None:
    return Message.objects.filter(workspace=workspace, idempotency_key=key).first()


def _resolve_phone_number(
    workspace, conversation: Conversation | None, phone_number: PhoneNumber | None
) -> PhoneNumber:
    if phone_number is not None:
        if phone_number.workspace_id != workspace.pk:
            raise ValueError("The phone number belongs to a different workspace.")
        if conversation is not None and conversation.phone_number_id != phone_number.pk:
            raise ValueError("The conversation uses a different phone number.")
        return phone_number
    if conversation is not None:
        return conversation.phone_number
    default = (
        PhoneNumber.objects.select_related("waba")
        .filter(workspace=workspace, is_default=True)
        .first()
    )
    if default is None:
        raise WhatsAppNotConnected("Connect a WhatsApp number and set a default number first.")
    return default


def _message_fields(workspace, content: Content, phone_number: PhoneNumber) -> dict[str, Any]:
    if isinstance(content, TextContent):
        return _text_fields(content)
    if isinstance(content, TemplateContent):
        return _template_fields(workspace, content, phone_number)
    if isinstance(content, MediaContent):
        return _media_fields(workspace, content)
    if isinstance(content, InteractiveContent):
        return _interactive_fields(content)
    raise TypeError(f"Unsupported message content {type(content).__name__}.")


def _interactive_fields(content: InteractiveContent) -> dict[str, Any]:
    from .interactive import InvalidInteractiveContent

    interactive = content.interactive
    if not isinstance(interactive, Mapping) or not interactive.get("type"):
        raise InvalidInteractiveContent("The interactive object needs a type.")
    summary = (content.summary or "").strip()
    if not summary:
        raise InvalidInteractiveContent("An interactive message needs a summary for the inbox.")
    return {
        "type": Message.Type.INTERACTIVE,
        "text": summary[:MAX_TEXT_LENGTH],
        "payload": {"type": "interactive", "interactive": _plain(interactive)},
    }


def _plain(value: Any) -> Any:
    """A JSON-ready deep copy (mappings and sequences become dicts and lists)."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


def _text_fields(content: TextContent) -> dict[str, Any]:
    body = content.body or ""
    if not body.strip():
        raise ValidationError({"text": ["This field may not be blank."]})
    if len(body) > MAX_TEXT_LENGTH:
        raise ValidationError(
            {"text": [f"Ensure this field has no more than {MAX_TEXT_LENGTH} characters."]}
        )
    return {
        "type": Message.Type.TEXT,
        "text": body,
        "payload": {"type": "text", "text": {"body": body, "preview_url": content.preview_url}},
    }


def _template_fields(
    workspace, content: TemplateContent, phone_number: PhoneNumber
) -> dict[str, Any]:
    template = content.template
    if template.workspace_id != workspace.pk or template.waba_id != phone_number.waba_id:
        raise ValidationError(
            {"template_id": ["The template belongs to a different WhatsApp Business Account."]}
        )
    if template.status != MessageTemplate.Status.APPROVED:
        raise TemplateNotApproved()
    body_params = [str(value) for value in content.body_params]
    header_param = content.header_param
    if content.header_media is not None:
        header_param = header_media_param(workspace, template, content.header_media, header_param)
    template_object = template_services.build_send_components(
        template,
        body_params=body_params,
        header_param=header_param,
        button_params=content.button_params,
    )
    header_variables = [content.header_param] if isinstance(content.header_param, str) else []
    try:
        text = template_services.render_preview(
            template, body_params, header_variables=header_variables
        )["body"]
    except ValidationError:
        text = ""
    return {
        "type": Message.Type.TEMPLATE,
        "text": text,
        "payload": {"type": "template", "template": template_object},
        "template": template,
        "template_name": template.name,
        "template_language": template.language,
        "template_category": template.category,
        "template_components": template_object["components"],
        # Uploaded to the sending number at dispatch; its media id replaces the placeholder.
        "media_asset": content.header_media,
    }


# Stands in for Meta's media id in a stored template payload until dispatch uploads the file.
HEADER_MEDIA_PENDING = "pending-upload"
HEADER_MEDIA_KINDS = {"IMAGE": "image", "VIDEO": "video", "DOCUMENT": "document"}
_KIND_WORDS = {"image": "a picture", "video": "a video", "document": "a document"}


def template_header_format(template: MessageTemplate) -> str | None:
    """The template's header format (``IMAGE``, ``TEXT``...), or None without a header."""
    for component in template.components or ():
        if isinstance(component, Mapping) and str(component.get("type", "")).upper() == "HEADER":
            return str(component.get("format", "")).upper() or "TEXT"
    return None


def check_header_media(workspace, template: MessageTemplate, asset: MediaAsset) -> str:
    """The Cloud API media kind (``image``...) for ``asset`` as ``template``'s header file.
    Raises a ValidationError on ``header_media_id`` when it doesn't fit."""
    if asset.workspace_id != workspace.pk:
        raise ValidationError({"header_media_id": ["The file belongs to a different workspace."]})
    kind = HEADER_MEDIA_KINDS.get(template_header_format(template) or "")
    if kind is None:
        raise ValidationError(
            {"header_media_id": ["This template has no picture, video or document header."]}
        )
    asset_kind = media_type_for(asset.mime_type)
    if asset_kind != kind:
        raise ValidationError(
            {
                "header_media_id": [
                    f"The template's header needs {_KIND_WORDS[kind]}, but this file is "
                    f"{_KIND_WORDS.get(asset_kind, 'another kind of file')}."
                ]
            }
        )
    return kind


def header_media_param(workspace, template: MessageTemplate, asset: MediaAsset, header_param):
    if header_param is not None:
        raise ValidationError(
            {"header_param": ["Send either a header file or a header value, not both."]}
        )
    kind = check_header_media(workspace, template, asset)
    param: dict[str, Any] = {"id": HEADER_MEDIA_PENDING}
    if kind == "document" and asset.file_name:
        param["filename"] = asset.file_name
    return param


def fill_header_media_id(payload: Mapping[str, Any], media_id: str) -> bool:
    """Put Meta's media id into a template payload's header placeholder; False if it has none."""
    template = payload.get("template") if isinstance(payload, Mapping) else None
    filled = False
    for component in (template or {}).get("components") or ():
        if not isinstance(component, dict) or component.get("type") != "header":
            continue
        for parameter in component.get("parameters") or ():
            kind = parameter.get("type") if isinstance(parameter, dict) else None
            media = parameter.get(kind) if kind in _KIND_WORDS else None
            if isinstance(media, dict) and media.get("id") == HEADER_MEDIA_PENDING:
                media["id"] = media_id
                filled = True
    return filled


def has_pending_header_media(payload: Mapping[str, Any]) -> bool:
    template = payload.get("template") if isinstance(payload, Mapping) else None
    for component in (template or {}).get("components") or ():
        if not isinstance(component, Mapping) or component.get("type") != "header":
            continue
        for parameter in component.get("parameters") or ():
            kind = parameter.get("type") if isinstance(parameter, Mapping) else None
            media = parameter.get(kind) if kind in _KIND_WORDS else None
            if isinstance(media, Mapping) and media.get("id") == HEADER_MEDIA_PENDING:
                return True
    return False


def media_type_for(mime_type: str) -> str:
    mime_type = (mime_type or "").lower()
    if mime_type == "image/webp":
        return Message.Type.STICKER
    for prefix, message_type in (
        ("image/", Message.Type.IMAGE),
        ("video/", Message.Type.VIDEO),
        ("audio/", Message.Type.AUDIO),
    ):
        if mime_type.startswith(prefix):
            return message_type
    return Message.Type.DOCUMENT


def _media_fields(workspace, content: MediaContent) -> dict[str, Any]:
    asset = content.asset
    if asset.workspace_id != workspace.pk:
        raise ValidationError({"media_id": ["The media file belongs to a different workspace."]})
    message_type = media_type_for(asset.mime_type)
    caption = content.caption or ""
    media: dict[str, Any] = {}
    if caption:
        if message_type in (Message.Type.AUDIO, Message.Type.STICKER):
            raise ValidationError({"caption": [f"A {message_type} message cannot have a caption."]})
        if len(caption) > MAX_CAPTION_LENGTH:
            raise ValidationError(
                {
                    "caption": [
                        f"Ensure this field has no more than {MAX_CAPTION_LENGTH} characters."
                    ]
                }
            )
        media["caption"] = caption
    if message_type == Message.Type.DOCUMENT and asset.file_name:
        media["filename"] = asset.file_name
    return {
        "type": message_type,
        "text": caption,
        # The Meta media id is added at dispatch, after uploading to the sending number.
        "payload": {"type": message_type, message_type: media},
        "media_asset": asset,
        "mime_type": asset.mime_type,
        "file_name": asset.file_name,
        "size": asset.size,
        "file": asset.file.name if asset.file else "",
    }
