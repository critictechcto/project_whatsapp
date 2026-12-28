"""Node handlers for the flow runtime (docs/contracts/flows.md, "Node types").

Each node type has an *enter* handler (the engine arrives at the node). Nodes that wait also have a
*reply* handler (the customer answered while the session waits at the node) and a *timeout*
handler (``no_reply_minutes``, ``timeout_minutes`` or a ``wait`` came due). Handlers return an
outcome that tells the engine what to do next:

- :class:`Follow` an output handle (an unconnected handle ends the session);
- :class:`Wait` for a reply or a timer;
- :class:`End` the session (``go_to_flow`` also names the flow to start next).

A handler raises :class:`NodeFailed` when the node can't run (a free-form send outside the 24-hour
window, the hourly send cap, a broken config): the engine records a ``failed`` step and ends the
session as ``failed``. The engine runs every handler in a savepoint, so a failed node leaves no
partial writes.

All sends go through ``apps.inbox.sending`` with source ``automation``, ``source_ref``
``flow:<flow_id>`` and the idempotency key ``flow:<session_id>:<node_id>:<trigger_key>``.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import cached_property
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import APIException

from apps.billing import entitlements
from apps.contacts import services as contact_services
from apps.contacts.models import ConsentEvent, Tag
from apps.inbox import interactive, sending
from apps.inbox import services as inbox_services
from apps.inbox.models import MediaAsset, Message
from apps.message_templates.models import MessageTemplate
from apps.tenants.models import Membership
from common.commerce import build_reply_id, parse_reply_id
from common.phone import InvalidPhoneNumber, normalize_e164

from .. import business_hours, consent, hooks, matching
from ..models import BusinessHours, Flow, FlowSession, FlowStepLog
from . import spec

if TYPE_CHECKING:  # pragma: no cover
    from apps.inbox.models import Conversation

logger = logging.getLogger(__name__)

Status = FlowSession.Status
StepStatus = FlowStepLog.Status

TAP_SCOPE = "flow"
SOURCE_REF_PREFIX = "flow:"
SEND_CAP_WINDOW = timedelta(hours=1)
TRIGGER_KEY_MAX_LENGTH = 128
LAST_REPLY = "last_reply"
MAX_VARIABLE_LENGTH = 1024
MAX_CONTACT_NAME = 255
MAX_ATTRIBUTES = 100  # as the contacts API (apps.contacts.serializers.MAX_ATTRIBUTES)
WAIT_UNITS = {"minutes": 1, "hours": 60, "days": 24 * 60}
STORE_ACTIONS = {
    "shop_menu": "send_shop_menu",
    "catalog": "send_catalog",
    "collection": "send_collection",
}
OPT_IN_YES, OPT_IN_NO = "yes", "no"
DEFAULT_RETRY_TEXT = {
    "text": "Please type your answer.",
    "number": "Please reply with a number, for example 25.",
    "email": "Please reply with a valid email address, for example name@example.com.",
    "phone": "Please reply with a valid phone number, for example 98765 43210.",
    "date": "Please reply with a date, for example 25/12/2026.",
}
DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d %Y",
    "%B %d %Y",
)


# --- Turn context and outcomes ------------------------------------------------------------------


@dataclass
class Budget:
    """Shared by every session a turn runs (``go_to_flow`` chains): the node count and the flows
    started, so a chain can't loop."""

    steps: int = 0
    flows: set[uuid.UUID] = field(default_factory=set)


@dataclass
class Turn:
    """One inbound message, tap or timer tick being handled for one session."""

    session: FlowSession
    conversation: Conversation
    trigger_key: str
    now: datetime
    message: Message | None = None
    budget: Budget = field(default_factory=Budget)
    key: str = ""
    _visits: dict[str, int] = field(default_factory=dict)

    @property
    def graph(self) -> Mapping[str, Any]:
        return self.session.version.graph or {}

    @cached_property
    def nodes(self) -> dict[str, Mapping[str, Any]]:
        return spec.nodes_by_id(self.graph)

    @property
    def contact(self):
        return self.conversation.contact

    @property
    def workspace(self):
        return self.conversation.workspace

    def begin(self, node_id: str) -> str:
        """Start handling ``node_id``; returns the step's trigger key. A node visited again in the
        same turn (a loop through a waiting node) gets ``<key>#<n>`` so its step stays unique."""
        visits = self._visits.get(node_id, 0) + 1
        self._visits[node_id] = visits
        key = self.trigger_key if visits == 1 else f"{self.trigger_key}#{visits}"
        self.key = key[:TRIGGER_KEY_MAX_LENGTH]
        return self.key

    def send_key(self, node_id: str) -> str:
        return f"flow:{self.session.pk}:{node_id}:{self.key}"


@dataclass(frozen=True, slots=True)
class Follow:
    """Continue through ``handle``. When it isn't connected the session ends as
    ``unconnected_status``."""

    handle: str
    detail: str = ""
    message_id: uuid.UUID | None = None
    status: str = StepStatus.SUCCEEDED
    unconnected_status: str = Status.COMPLETED


@dataclass(frozen=True, slots=True)
class Wait:
    """Pause the session: ``waiting_reply`` (with an optional deadline) or ``waiting_timer``."""

    status: str
    wait_until: datetime | None = None
    detail: str = ""
    message_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class End:
    """End the session as ``session_status``; ``then_start`` is the ``go_to_flow`` target."""

    session_status: str
    step_status: str = StepStatus.SUCCEEDED
    detail: str = ""
    message_id: uuid.UUID | None = None
    then_start: Flow | None = None


Outcome = Follow | Wait | End


class NodeFailed(Exception):
    """The node can't run; the engine fails the step and ends the session as ``failed``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --- Helpers ------------------------------------------------------------------------------------


def config_of(node: Mapping[str, Any]) -> Mapping[str, Any]:
    config = node.get("config")
    return config if isinstance(config, Mapping) else {}


def tap_id(session: FlowSession, node_id: str, option_id: str) -> str:
    """``upc:flow:<session_hex>:<node_id>:<option_id>``."""
    return build_reply_id(TAP_SCOPE, session.pk.hex, node_id, option_id)


@dataclass(frozen=True, slots=True)
class FlowTap:
    session_id: uuid.UUID
    node_id: str
    option_id: str


def parse_tap(value: object) -> FlowTap | None:
    """The tapped flow button or row, or None when ``value`` is not a flow reply id."""
    reply = parse_reply_id(value)
    if reply is None or reply.scope != TAP_SCOPE or len(reply.args) != 2:
        return None
    try:
        session_id = uuid.UUID(hex=reply.action)
    except ValueError:
        return None
    node_id, option_id = reply.args
    if not spec.ID_PATTERN.fullmatch(node_id) or not spec.ID_PATTERN.fullmatch(option_id):
        return None
    return FlowTap(session_id=session_id, node_id=node_id, option_id=option_id)


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _minutes(value: Any) -> int | None:
    """A positive number of minutes (capped at the 30-day maximum), or None."""
    if isinstance(value, bool):
        return None
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    if minutes <= 0:
        return None
    return min(minutes, spec.MAX_WAIT_MINUTES)


def _deadline(turn: Turn, minutes: Any) -> datetime | None:
    value = _minutes(minutes)
    return turn.now + timedelta(minutes=value) if value else None


def resolve(turn: Turn, name: str) -> str:
    """The value of a placeholder name; unknown names are empty."""
    contact = turn.contact
    variables = turn.session.variables if isinstance(turn.session.variables, dict) else {}
    value: Any
    if name == "contact.name":
        value = contact.name
    elif name == "contact.phone":
        value = contact.phone_e164
    elif name == "contact.email":
        value = contact.email
    elif name.startswith(spec.ATTRIBUTE_PREFIX):
        attributes = contact.attributes if isinstance(contact.attributes, dict) else {}
        value = attributes.get(name[len(spec.ATTRIBUTE_PREFIX) :])
    else:
        value = variables.get(name)
    if value is None or isinstance(value, dict | list):
        return ""
    return str(value)


def render(turn: Turn, text: Any, max_length: int | None = None) -> str:
    """Fill ``{{placeholders}}`` in ``text``; the result is cut to ``max_length``."""
    rendered = spec.PLACEHOLDER_PATTERN.sub(
        lambda match: resolve(turn, match.group(1)), str(text or "")
    )
    return rendered[:max_length] if max_length else rendered


def set_variable(turn: Turn, name: str, value: str) -> None:
    variables = dict(turn.session.variables) if isinstance(turn.session.variables, dict) else {}
    variables[name] = value[:MAX_VARIABLE_LENGTH]
    turn.session.variables = variables


def _reply_text(turn: Turn) -> str:
    return (turn.message.text or "").strip() if turn.message is not None else ""


def _flow_sends_last_hour(turn: Turn) -> int:
    return Message.objects.filter(
        conversation_id=turn.conversation.pk,
        direction=Message.Direction.OUTBOUND,
        source=Message.Source.AUTOMATION,
        source_ref__startswith=SOURCE_REF_PREFIX,
        created_at__gte=turn.now - SEND_CAP_WINDOW,
    ).count()


def check_send_cap(turn: Turn) -> None:
    if _flow_sends_last_hour(turn) >= spec.MAX_FLOW_SENDS_PER_HOUR:
        raise NodeFailed(
            "hourly_limit",
            f"Hourly limit: {spec.MAX_FLOW_SENDS_PER_HOUR} flow messages were already sent in "
            "this conversation in the last hour.",
        )


def send(turn: Turn, node_id: str, content: sending.Content) -> Message:
    """Send ``content`` for ``node_id`` through the one sending path. Policy errors (outside the
    24-hour window, opted out, number not connected) and invalid content raise NodeFailed."""
    check_send_cap(turn)
    try:
        return sending.send_message(
            workspace=turn.workspace,
            contact=turn.contact,
            content=content,
            conversation=turn.conversation,
            source=Message.Source.AUTOMATION,
            source_ref=f"{SOURCE_REF_PREFIX}{turn.session.flow_id}",
            idempotency_key=turn.send_key(node_id),
        )
    except sending.SendPolicyError as exc:
        raise NodeFailed(exc.default_code, str(exc.detail)) from exc
    except APIException as exc:
        raise NodeFailed("invalid_message", _api_detail(exc)) from exc
    except ValueError as exc:  # interactive.InvalidInteractiveContent and wrong references
        raise NodeFailed("invalid_message", str(exc)) from exc


def _api_detail(exc: APIException) -> str:
    detail = exc.detail
    if isinstance(detail, Mapping):
        return "; ".join(f"{key}: {_api_detail_value(value)}" for key, value in detail.items())
    return _api_detail_value(detail)


def _api_detail_value(value: Any) -> str:
    if isinstance(value, list | tuple):
        return " ".join(_api_detail_value(item) for item in value)
    if isinstance(value, Mapping):
        return "; ".join(f"{key}: {_api_detail_value(item)}" for key, item in value.items())
    return str(value)


def _sent(message: Message) -> uuid.UUID:
    return message.pk


# --- Options (buttons, list rows, opt-in) -------------------------------------------------------


def _options(node: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """``(option_id, title, handle)`` for the node's buttons or rows."""
    config = config_of(node)
    node_type = node.get("type")
    if node_type == spec.SEND_BUTTONS:
        return [
            (str(b.get("id")), str(b.get("title") or ""), spec.button_handle(str(b.get("id"))))
            for b in config.get("buttons") or ()
            if isinstance(b, Mapping)
        ]
    if node_type == spec.SEND_LIST:
        return [
            (str(r.get("id")), str(r.get("title") or ""), spec.row_handle(str(r.get("id"))))
            for r in config.get("rows") or ()
            if isinstance(r, Mapping)
        ]
    if node_type == spec.OPT_IN_REQUEST:
        yes_label, no_label = _opt_in_labels(config)
        return [(OPT_IN_YES, yes_label, OPT_IN_YES), (OPT_IN_NO, no_label, OPT_IN_NO)]
    return []


def _opt_in_labels(config: Mapping[str, Any]) -> tuple[str, str]:
    yes_label = str(config.get("yes_label") or "").strip() or consent.DEFAULT_YES_LABEL
    no_label = str(config.get("no_label") or "").strip() or consent.DEFAULT_NO_LABEL
    return yes_label, no_label


def _chosen(turn: Turn, node: Mapping[str, Any], option_id: str | None):
    """The ``(option_id, title, handle)`` the customer picked, by tap or by typing a title."""
    options = _options(node)
    if option_id is not None:
        for option in options:
            if option[0] == option_id:
                return option
    typed = matching.normalize(_reply_text(turn))
    if typed:
        for option in options:
            if matching.normalize(option[1]) == typed:
                return option
    return None


def _options_content(turn: Turn, node: Mapping[str, Any]) -> sending.Content:
    config = config_of(node)
    node_id = str(node.get("id"))
    body = render(turn, config.get("text"), interactive.MAX_BODY)
    header = str(config.get("header") or "").strip() or None
    footer = str(config.get("footer") or "").strip() or None
    session = turn.session
    if node.get("type") == spec.SEND_LIST:
        rows = [
            interactive.ListRow(
                id=tap_id(session, node_id, str(row.get("id"))),
                title=str(row.get("title") or ""),
                description=str(row.get("description") or ""),
            )
            for row in config.get("rows") or ()
            if isinstance(row, Mapping)
        ]
        return interactive.list_message(
            body,
            str(config.get("button_label") or "").strip() or "Choose",
            [interactive.ListSection(title="", rows=rows)],
            header=header,
            footer=footer,
        )
    buttons = [(tap_id(session, node_id, option), title) for option, title, _ in _options(node)]
    if node.get("type") == spec.OPT_IN_REQUEST:
        return interactive.reply_buttons(body, buttons)
    return interactive.reply_buttons(body, buttons, header=header, footer=footer)


def _send_options(turn: Turn, node: Mapping[str, Any], detail: str) -> Wait:
    try:
        content = _options_content(turn, node)
    except ValueError as exc:
        raise NodeFailed("invalid_message", str(exc)) from exc
    sent = send(turn, str(node.get("id")), content)
    return Wait(
        Status.WAITING_REPLY,
        _deadline(turn, config_of(node).get("no_reply_minutes")),
        detail,
        _sent(sent),
    )


def _other_or_reprompt(turn: Turn, node: Mapping[str, Any], has_other: bool) -> Outcome:
    """Any other reply: follow ``other`` when connected, else send the message again (at most
    ``MAX_REPROMPTS`` times), then complete the session."""
    if has_other:
        return Follow("other", "Reply didn't match an option.")
    session = turn.session
    if session.retries < spec.MAX_REPROMPTS:
        session.retries += 1
        return _send_options(
            turn,
            node,
            f"Reply didn't match an option; sent again ({session.retries} of "
            f"{spec.MAX_REPROMPTS}).",
        )
    return End(Status.COMPLETED, detail="Reply didn't match an option; no more reminders.")


# --- Enter handlers -----------------------------------------------------------------------------


def enter_start(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return Follow("next", f"Started ({turn.session.source}).")


def enter_send_message(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    node_id = str(node.get("id"))
    if config.get("media_id"):
        # The uploaded file goes out as a real image, video or document; the text is its caption.
        asset = MediaAsset.objects.filter(
            workspace=turn.workspace, pk=_uuid(config["media_id"])
        ).first()
        if asset is None:
            raise NodeFailed("media_missing", "The file of this step is missing. Upload it again.")
        caption = render(turn, config.get("text"), sending.MAX_CAPTION_LENGTH).strip()
        sent = send(turn, node_id, sending.MediaContent(asset, caption=caption))
        return Follow("next", "File sent.", _sent(sent))
    text = render(turn, config.get("text"), sending.MAX_TEXT_LENGTH).strip()
    if not text:
        raise NodeFailed("empty_message", "The message is empty after filling in placeholders.")
    sent = send(turn, node_id, sending.TextContent(text))
    return Follow("next", "Message sent.", _sent(sent))


def enter_send_options(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return _send_options(turn, node, "Waiting for a reply.")


def enter_ask_question(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    text = render(turn, config.get("text"), interactive.MAX_BODY).strip()
    if not text:
        raise NodeFailed("empty_message", "The question is empty after filling in placeholders.")
    sent = send(turn, str(node.get("id")), sending.TextContent(text))
    return Wait(
        Status.WAITING_REPLY,
        _deadline(turn, config.get("timeout_minutes")),
        "Waiting for an answer.",
        _sent(sent),
    )


def enter_condition(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    test = config.get("test")
    result = evaluate_condition(turn, config)
    return Follow("yes" if result else "no", f"{test}: {'yes' if result else 'no'}.")


def evaluate_condition(turn: Turn, config: Mapping[str, Any]) -> bool:
    test = config.get("test")
    if test == "reply_contains":
        values = [str(v) for v in config.get("values") or () if str(v).strip()]
        return matching.keyword_matches(resolve(turn, LAST_REPLY), values, matching.CONTAINS)
    if test in ("variable_equals", "variable_contains", "variable_empty"):
        current = resolve(turn, str(config.get("variable") or "")).strip().casefold()
        expected = str(config.get("value") or "").strip().casefold()
        if test == "variable_empty":
            return not current
        if test == "variable_equals":
            return current == expected
        return bool(expected) and expected in current
    if test == "has_tag":
        tag_id = _uuid(config.get("tag_id"))
        return tag_id is not None and turn.contact.tags.filter(pk=tag_id).exists()
    if test == "business_hours":
        return _inside_business_hours(turn)
    raise NodeFailed("invalid_config", f"Unknown condition {test!r}.")


def _inside_business_hours(turn: Turn) -> bool:
    hours = BusinessHours.objects.filter(workspace_id=turn.workspace.pk).first()
    if hours is None:
        return True
    return not business_hours.is_outside(
        enabled=hours.enabled,
        schedule=hours.schedule,
        moment=turn.now,
        time_zone=turn.workspace.time_zone,
    )


def _tags(turn: Turn, config: Mapping[str, Any]) -> list[Tag]:
    ids = [tag_id for tag_id in map(_uuid, config.get("tag_ids") or ()) if tag_id]
    return list(Tag.objects.filter(workspace_id=turn.workspace.pk, pk__in=ids))


def enter_add_tags(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    tags = _tags(turn, config_of(node))
    if not tags:
        return Follow("next", "None of the tags exist any more.", status=StepStatus.SKIPPED)
    contact_services.add_tags(turn.contact, tags)
    return Follow("next", f"Added {len(tags)} tag(s).")


def enter_remove_tags(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    tags = _tags(turn, config_of(node))
    if not tags:
        return Follow("next", "None of the tags exist any more.", status=StepStatus.SKIPPED)
    contact_services.remove_tags(turn.contact, tags)
    return Follow("next", f"Removed {len(tags)} tag(s).")


def save_contact_field(turn: Turn, field_name: str, key: str, value: str) -> str:
    """Save ``value`` to the contact's name, email or attribute ``key``. Returns "" when saved,
    else why not."""
    contact = turn.contact
    if field_name == "name":
        contact.name = value[:MAX_CONTACT_NAME]
        contact.save(update_fields=["name", "updated_at"])
        return ""
    if field_name == "email":
        try:
            validate_email(value)
        except DjangoValidationError:
            return "Not a valid email address."
        contact.email = value
        contact.save(update_fields=["email", "updated_at"])
        return ""
    if field_name == "attribute":
        if not key:
            return "No attribute key."
        attributes = dict(contact.attributes) if isinstance(contact.attributes, dict) else {}
        if key not in attributes and len(attributes) >= MAX_ATTRIBUTES:
            return f"The contact already has {MAX_ATTRIBUTES} attributes."
        attributes[key] = value
        contact.attributes = attributes
        contact.save(update_fields=["attributes", "updated_at"])
        return ""
    return f"Unknown contact field {field_name!r}."


def enter_set_contact_field(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    field_name = str(config.get("field") or "")
    value = render(turn, config.get("value"), MAX_VARIABLE_LENGTH).strip()
    problem = save_contact_field(turn, field_name, str(config.get("key") or ""), value)
    if problem:
        return Follow("next", problem, status=StepStatus.SKIPPED)
    return Follow("next", f"Saved the contact {field_name}.")


def _assign(turn: Turn, user_id: Any) -> bool:
    user_uuid = _uuid(user_id)
    membership = (
        Membership.objects.select_related("user")
        .filter(workspace_id=turn.workspace.pk, user_id=user_uuid)
        .first()
        if user_uuid
        else None
    )
    if membership is None:
        return False
    inbox_services.assign(turn.conversation, membership.user, actor=None)
    return True


def enter_assign(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    if not _assign(turn, config_of(node).get("user_id")):
        return Follow(
            "next",
            "The assignee is no longer a member of this workspace.",
            status=StepStatus.SKIPPED,
        )
    return Follow("next", "Conversation assigned.")


def enter_handover(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    text = render(turn, config.get("text"), sending.MAX_TEXT_LENGTH).strip()
    message_id = None
    if text:
        message_id = _sent(send(turn, str(node.get("id")), sending.TextContent(text)))
    detail = "Handed over to the team."
    if config.get("user_id"):
        detail = (
            "Handed over and assigned."
            if _assign(turn, config.get("user_id"))
            else "Handed over; the assignee is no longer a member of this workspace."
        )
    return End(Status.HANDED_OVER, detail=detail, message_id=message_id)


def enter_send_template(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    """As the rule action ``send_template``: a failure follows ``failed``."""
    config = config_of(node)
    try:
        sent = _send_template(turn, str(node.get("id")), config)
    except NodeFailed as exc:
        if exc.code == "hourly_limit":
            raise
        return Follow(
            "failed",
            f"{exc.code}: {exc.message}",
            status=StepStatus.FAILED,
            unconnected_status=Status.FAILED,
        )
    return Follow("next", "Template sent.", _sent(sent))


def _send_template(turn: Turn, node_id: str, config: Mapping[str, Any]) -> Message:
    from .. import engine as rule_engine  # the rule action's variable resolution

    template_id = _uuid(config.get("template_id"))
    template = (
        MessageTemplate.objects.filter(workspace_id=turn.workspace.pk, pk=template_id).first()
        if template_id
        else None
    )
    if template is None:
        raise NodeFailed("template_not_found", "The template no longer exists.")
    params = []
    for position, raw in enumerate(config.get("body_params") or (), start=1):
        source = dict(raw) if isinstance(raw, Mapping) else {}
        if source.get("source") == "static":
            source["value"] = render(turn, source.get("value"), MAX_VARIABLE_LENGTH)
            source["fallback"] = render(turn, source.get("fallback"), MAX_VARIABLE_LENGTH)
        value = rule_engine.resolve_variable(turn.contact, source)
        if not value:
            raise NodeFailed(
                "missing_variable",
                f"Body variable {{{{{position}}}}} has no value for this contact and no fallback.",
            )
        params.append(value)
    header_media = None
    if config.get("header_media_id"):
        header_media = MediaAsset.objects.filter(
            workspace_id=turn.workspace.pk, pk=_uuid(config.get("header_media_id"))
        ).first()
        if header_media is None:
            raise NodeFailed(
                "header_file_missing", "The header file was deleted. Add it again in the flow."
            )
    content = sending.TemplateContent(
        template,
        body_params=params,
        header_media=header_media,
        button_params=rule_engine.offer_code_params(template, config),
    )
    return send(turn, node_id, content)


def enter_send_store(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    """Run the commerce action hook; the shop bot takes the conversation from here."""
    config = config_of(node)
    action_type = STORE_ACTIONS.get(str(config.get("kind") or ""))
    handler = hooks.get_commerce_action(action_type) if action_type else None
    if handler is None or not entitlements.has_feature(turn.workspace, entitlements.COMMERCE):
        return End(Status.COMPLETED, StepStatus.SKIPPED, hooks.STORE_UNAVAILABLE)
    check_send_cap(turn)
    node_id = str(node.get("id"))
    # The hook builds its idempotency key from ``rule.pk`` and ``message.wamid`` and uses
    # ``rule.pk`` as the source_ref, so both stand in for this flow step.
    rule = SimpleNamespace(pk=f"{SOURCE_REF_PREFIX}{turn.session.flow_id}")
    message = SimpleNamespace(
        pk=turn.message.pk if turn.message is not None else None,
        wamid=f"{turn.session.pk.hex}:{node_id}:{turn.key}",
        workspace=turn.workspace,
        workspace_id=turn.workspace.pk,
    )
    action_config = {"collection_id": config.get("collection_id")}
    try:
        result = handler(
            rule=rule,
            message=message,
            conversation=turn.conversation,
            config=action_config,
            index=0,
        )
    except hooks.ActionSkipped as exc:
        return End(Status.COMPLETED, StepStatus.SKIPPED, exc.message)
    except hooks.ActionFailed as exc:
        raise NodeFailed(exc.code, exc.message) from exc
    except sending.SendPolicyError as exc:
        raise NodeFailed(exc.default_code, str(exc.detail)) from exc
    except APIException as exc:
        raise NodeFailed("invalid_message", _api_detail(exc)) from exc
    except ValueError as exc:
        raise NodeFailed("invalid_message", str(exc)) from exc
    message_id = _uuid((result or {}).get("message_id"))
    return End(
        Status.COMPLETED, detail="Store sent; the shop bot takes over.", message_id=message_id
    )


def enter_wait(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    config = config_of(node)
    amount = _minutes(config.get("amount"))
    unit = WAIT_UNITS.get(str(config.get("unit") or ""))
    if amount is None or unit is None:
        raise NodeFailed("invalid_config", "The wait needs an amount and a unit.")
    minutes = min(amount * unit, spec.MAX_WAIT_MINUTES)
    return Wait(
        Status.WAITING_TIMER,
        turn.now + timedelta(minutes=minutes),
        f"Waiting {minutes} minute(s).",
    )


def enter_go_to_flow(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    flow_id = _uuid(config_of(node).get("flow_id"))
    target = (
        Flow.objects.select_related("published_version")
        .filter(workspace_id=turn.workspace.pk, pk=flow_id)
        .first()
        if flow_id
        else None
    )
    if target is None:
        raise NodeFailed("flow_not_found", "The flow to go to no longer exists.")
    if target.status != Flow.Status.ACTIVE or target.published_version is None:
        raise NodeFailed("flow_not_active", "The flow to go to isn't active.")
    if target.phone_number_id and target.phone_number_id != turn.conversation.phone_number_id:
        raise NodeFailed("flow_not_active", "The flow to go to is for a different number.")
    if target.pk in turn.budget.flows:
        raise NodeFailed("flow_loop", "Going to this flow would repeat a flow in the same turn.")
    return End(Status.COMPLETED, detail=f"Went to flow {target.name!r}.", then_start=target)


def enter_end(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return End(Status.COMPLETED, detail="Flow ended.")


# --- Reply handlers -----------------------------------------------------------------------------


def reply_options(turn: Turn, node: Mapping[str, Any], option_id: str | None) -> Outcome:
    chosen = _chosen(turn, node, option_id)
    if chosen is not None:
        return Follow(chosen[2], f"Chose {chosen[1]!r}.")
    has_other = spec.outgoing(turn.graph, str(node.get("id")), "other") is not None
    return _other_or_reprompt(turn, node, has_other)


def reply_opt_in(turn: Turn, node: Mapping[str, Any], option_id: str | None) -> Outcome:
    chosen = _chosen(turn, node, option_id)
    if chosen is None:
        return _other_or_reprompt(turn, node, has_other=False)
    answer = chosen[0]
    config = config_of(node)
    message = turn.message
    if answer == OPT_IN_YES:
        contact_services.record_opt_in(
            turn.contact,
            source=ConsentEvent.Source.WHATSAPP_BUTTON,
            evidence=f"Tapped {chosen[1]!r} on an opt-in request sent by a chatbot flow.",
            wamid=(message.wamid or "") if message is not None else "",
            occurred_at=(message.sent_at or message.created_at) if message is not None else None,
        )
        text = str(config.get("confirmation_text") or "").strip()
        detail = "Opted in to marketing messages."
    else:
        text = str(config.get("decline_text") or "").strip()
        detail = "Declined marketing messages."
    message_id = None
    if text:
        message_id = _sent(
            send(
                turn,
                str(node.get("id")),
                sending.TextContent(render(turn, text, sending.MAX_TEXT_LENGTH)),
            )
        )
    return Follow(answer, detail, message_id)


def parse_answer(answer_type: str, text: str) -> str | None:
    """The answer normalised for ``answer_type``, or None when it isn't valid."""
    text = (text or "").strip()
    if not text:
        return None
    if answer_type == "number":
        candidate = re.sub(r"[,\s]", "", text)
        try:
            number = Decimal(candidate)
        except InvalidOperation:
            return None
        return candidate if number.is_finite() else None
    if answer_type == "email":
        try:
            validate_email(text)
        except DjangoValidationError:
            return None
        return text
    if answer_type == "phone":
        try:
            return normalize_e164(text)
        except InvalidPhoneNumber:
            return None
    if answer_type == "date":
        return _parse_date(text)
    return text[:MAX_VARIABLE_LENGTH]


def _parse_date(text: str) -> str | None:
    cleaned = " ".join(text.replace(",", " ").split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _save_answer(turn: Turn, save_to: Mapping[str, Any], value: str) -> str:
    kind = save_to.get("kind")
    key = str(save_to.get("key") or "")
    if kind == "variable":
        if not spec.VARIABLE_NAME_PATTERN.fullmatch(key):
            return "No variable name."
        set_variable(turn, key, value)
        return ""
    if kind == "contact_name":
        return save_contact_field(turn, "name", "", value)
    if kind == "contact_email":
        return save_contact_field(turn, "email", "", value)
    if kind == "attribute":
        return save_contact_field(turn, "attribute", key, value)
    return f"Unknown place to save the answer: {kind!r}."


def reply_ask_question(turn: Turn, node: Mapping[str, Any], option_id: str | None) -> Outcome:
    config = config_of(node)
    answer_type = str(config.get("answer_type") or "text")
    save_to = config.get("save_to") if isinstance(config.get("save_to"), Mapping) else {}
    value = parse_answer(answer_type, _reply_text(turn))
    if value is not None and save_to.get("kind") == "contact_email":
        value = parse_answer("email", value)
    if value is not None:
        problem = _save_answer(turn, save_to, value)
        if problem:
            return Follow("answered", f"Answer received but not saved: {problem}")
        return Follow("answered", "Answer saved.")

    session = turn.session
    try:
        retries = max(0, min(int(config.get("retries", 2)), 5))
    except (TypeError, ValueError):
        retries = 2
    if session.retries < retries:
        session.retries += 1
        text = render(turn, config.get("retry_text"), interactive.MAX_BODY).strip()
        text = text or DEFAULT_RETRY_TEXT.get(answer_type, DEFAULT_RETRY_TEXT["text"])
        sent = send(turn, str(node.get("id")), sending.TextContent(text))
        return Wait(
            Status.WAITING_REPLY,
            _deadline(turn, config.get("timeout_minutes")),
            f"Invalid answer; asked again ({session.retries} of {retries}).",
            _sent(sent),
        )
    return Follow("invalid", "Invalid answer; no retries left.")


# --- Timeout handlers ---------------------------------------------------------------------------


def timeout_no_reply(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return Follow("no_reply", "No reply in time.")


def timeout_ask_question(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return Follow("timeout", "No answer in time.")


def timeout_wait(turn: Turn, node: Mapping[str, Any]) -> Outcome:
    return Follow("next", "Wait finished.")


EnterHandler = Callable[[Turn, Mapping[str, Any]], Outcome]
ReplyHandler = Callable[[Turn, Mapping[str, Any], str | None], Outcome]

ENTER: dict[str, EnterHandler] = {
    spec.START: enter_start,
    spec.SEND_MESSAGE: enter_send_message,
    spec.SEND_BUTTONS: enter_send_options,
    spec.SEND_LIST: enter_send_options,
    spec.ASK_QUESTION: enter_ask_question,
    spec.CONDITION: enter_condition,
    spec.ADD_TAGS: enter_add_tags,
    spec.REMOVE_TAGS: enter_remove_tags,
    spec.SET_CONTACT_FIELD: enter_set_contact_field,
    spec.ASSIGN: enter_assign,
    spec.HANDOVER: enter_handover,
    spec.OPT_IN_REQUEST: enter_send_options,
    spec.SEND_TEMPLATE: enter_send_template,
    spec.SEND_STORE: enter_send_store,
    spec.WAIT: enter_wait,
    spec.GO_TO_FLOW: enter_go_to_flow,
    spec.END: enter_end,
}
REPLY: dict[str, ReplyHandler] = {
    spec.SEND_BUTTONS: reply_options,
    spec.SEND_LIST: reply_options,
    spec.OPT_IN_REQUEST: reply_opt_in,
    spec.ASK_QUESTION: reply_ask_question,
}
TIMEOUT: dict[str, EnterHandler] = {
    spec.SEND_BUTTONS: timeout_no_reply,
    spec.SEND_LIST: timeout_no_reply,
    spec.OPT_IN_REQUEST: timeout_no_reply,
    spec.ASK_QUESTION: timeout_ask_question,
    spec.WAIT: timeout_wait,
}

__all__ = (
    "ENTER",
    "REPLY",
    "TIMEOUT",
    "Budget",
    "End",
    "FlowTap",
    "Follow",
    "NodeFailed",
    "Turn",
    "Wait",
    "parse_answer",
    "parse_tap",
    "render",
    "tap_id",
)
