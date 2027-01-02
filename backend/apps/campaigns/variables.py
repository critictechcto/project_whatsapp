"""Template variables for campaigns: which placeholders a template needs, whether a
``VariableMapping`` fills them, and resolving a mapping for one contact into send parameters.

A mapping is ``{"body": [source], "header": source | None, "buttons": {"<index>": source}}`` where a
source is ``{"source": "contact_field" | "attribute" | "static" | "media", "value": str,
"fallback": str}``.

A picture, video or document header takes ``{"source": "media", "value": "<MediaAsset id>"}``: one
uploaded file for every recipient, sent by Meta media id (uploaded once per sending number, see
``apps.inbox.sending.TemplateContent``). Campaigns saved before that map a ``static`` public link,
which still sends as ``{"link"}``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from apps.contacts import services as contact_services
from apps.inbox.sending import TemplateContent
from apps.message_templates import services as template_services
from apps.message_templates import validators
from apps.message_templates.models import MessageTemplate
from common.commerce import RESERVED_REPLY_ID_MESSAGE, is_reserved_reply_id

CONTACT_FIELDS = ("name", "phone_e164", "email")
MEDIA_HEADER_FORMATS = ("IMAGE", "VIDEO", "DOCUMENT")

HEADER_TEXT = "text"
HEADER_MEDIA = "media"  # an uploaded file (source "media") or, in older campaigns, a public link
MEDIA_SOURCE = "media"
HEADER_UNSUPPORTED = "unsupported"  # LOCATION headers need coordinates, not a single value


@dataclass(frozen=True, slots=True)
class TemplateSlots:
    body: int
    header: str | None = None
    # Button index -> whether a value is required. Buttons that take no parameter are absent.
    buttons: dict[int, bool] = field(default_factory=dict)
    # The copy-code (offer code) button's index: one fixed code for every recipient.
    copy_code: int | None = None


def _components(template: MessageTemplate) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for component in template.components or []:
        if isinstance(component, Mapping) and isinstance(component.get("type"), str):
            result.setdefault(component["type"].upper(), component)
    return result


def template_slots(template: MessageTemplate) -> TemplateSlots:
    components = _components(template)
    is_authentication = template.category == MessageTemplate.Category.AUTHENTICATION
    body = components.get("BODY") or {}
    body_count = 1 if is_authentication else validators.variable_count(body.get("text"))

    header_kind = None
    header = components.get("HEADER")
    if header is not None and not is_authentication:
        header_format = str(header.get("format", "")).upper()
        if header_format == validators.TEXT_HEADER:
            header_kind = HEADER_TEXT if validators.variable_count(header.get("text")) else None
        elif header_format in MEDIA_HEADER_FORMATS:
            header_kind = HEADER_MEDIA
        else:
            header_kind = HEADER_UNSUPPORTED

    buttons: dict[int, bool] = {}
    copy_code = None
    raw_buttons = (components.get("BUTTONS") or {}).get("buttons")
    for index, button in enumerate(raw_buttons if isinstance(raw_buttons, list) else []):
        if not isinstance(button, Mapping):
            continue
        button_type = str(button.get("type", "")).upper()
        url_variable = button_type == "URL" and validators.variable_count(button.get("url"))
        if url_variable or button_type == "COPY_CODE":
            buttons[index] = True
            if button_type == "COPY_CODE":
                copy_code = index
        elif button_type in ("OTP", "QUICK_REPLY"):
            buttons[index] = False
    return TemplateSlots(body=body_count, header=header_kind, buttons=buttons, copy_code=copy_code)


def mapping_errors(template: MessageTemplate, mapping: Mapping[str, Any]) -> dict[str, list[str]]:
    """Field errors when ``mapping`` doesn't match the template's placeholders (empty when ok)."""
    slots = template_slots(template)
    errors: dict[str, list[str]] = {}

    body = mapping.get("body") or []
    if len(body) != slots.body:
        errors["body"] = [
            f"The template body has {slots.body} variable(s); map exactly {slots.body} "
            f"(got {len(body)})."
        ]

    header = mapping.get("header")
    if slots.header == HEADER_UNSUPPORTED:
        errors["header"] = [
            template_services.send_problem(template)
            or "This template's header can't be sent from UpChatz yet."
        ]
    elif slots.header is None and header is not None:
        errors["header"] = ["This template's header has no variable."]
    elif slots.header == HEADER_TEXT and header is None:
        errors["header"] = ["Map a value for the header variable."]
    elif slots.header == HEADER_MEDIA and header is None:
        errors["header"] = ["Add the picture, video or document for the header."]
    elif (
        isinstance(header, Mapping)
        and header.get("source") == MEDIA_SOURCE
        and (slots.header != HEADER_MEDIA)
    ):
        errors["header"] = ["Only picture, video or document headers take a file."]

    buttons = mapping.get("buttons") or {}
    button_errors = []
    for key in buttons:
        if int(key) not in slots.buttons:
            button_errors.append(f"Button {key} takes no variable.")
    for index, required in slots.buttons.items():
        if required and str(index) not in buttons:
            button_errors.append(f"Map a value for button {index}.")
    if slots.copy_code is not None and (
        problem := _offer_code_problem(buttons.get(str(slots.copy_code)))
    ):
        button_errors.append(problem)
    for key, source in buttons.items():
        if _uses_reserved_reply_id(source):
            button_errors.append(f"Button {key}: {RESERVED_REPLY_ID_MESSAGE}")
    for index, text in _quick_reply_texts(template).items():
        # Sent without a value, a quick reply's text may come back as its reply id.
        if str(index) not in buttons and is_reserved_reply_id(text):
            button_errors.append(f"Button {index}: {RESERVED_REPLY_ID_MESSAGE}")
    if button_errors:
        errors["buttons"] = button_errors
    return errors


def _quick_reply_texts(template: MessageTemplate) -> dict[int, str]:
    raw_buttons = (_components(template).get("BUTTONS") or {}).get("buttons")
    return {
        index: str(button.get("text") or "")
        for index, button in enumerate(raw_buttons if isinstance(raw_buttons, list) else [])
        if isinstance(button, Mapping) and str(button.get("type", "")).upper() == "QUICK_REPLY"
    }


def _uses_reserved_reply_id(source: Any) -> bool:
    """Whether a button source's fixed text or fallback uses the reserved ``upc:`` prefix.
    A contact field or attribute is checked per recipient when it is sent
    (``tasks.RESERVED_REPLY_ID``)."""
    if not isinstance(source, Mapping):
        return False
    fixed = source.get("value") if source.get("source") == "static" else None
    return is_reserved_reply_id(fixed) or is_reserved_reply_id(source.get("fallback"))


def _offer_code_problem(source: Any) -> str | None:
    """A fixed offer code (the same for every recipient) is checked here against Meta's 20 for
    coupon templates (limited-time offers, capped at 15, can't be sent from UpChatz), so campaigns
    saved before the check with a 16-20 character code keep saving and launching.
    A contact field or attribute gives each contact their own code, which
    Meta allows: each recipient's value (or the fallback) is checked when it is sent, so one bad
    code fails only that recipient (``tasks.INVALID_OFFER_CODE``). A blank fixed code is left to
    :func:`blank_value_errors`: drafts may hold one."""
    if not isinstance(source, Mapping) or source.get("source") != "static":
        return None
    value = str(source.get("value") or "")
    if not value.strip():
        return None
    return validators.coupon_code_error(value)


def blank_value_errors(mapping: Mapping[str, Any]) -> dict[str, list[str]]:
    """Field errors for fixed-text or attribute sources left blank. Drafts may hold them (the
    wizard saves before the variables step); launching and resuming may not."""

    def blank(source: Any) -> bool:
        return (
            isinstance(source, Mapping)
            and source.get("source") != "contact_field"
            and not str(source.get("value") or "").strip()
        )

    errors: dict[str, list[str]] = {}
    header = mapping.get("header")
    if blank(header):
        errors["header"] = [
            "Add the picture, video or document for the header."
            if header.get("source") == MEDIA_SOURCE
            else "Fill in the header value."
        ]
    body = [
        f"Fill in variable {{{{{position}}}}}."
        for position, source in enumerate(mapping.get("body") or [], start=1)
        if blank(source)
    ]
    if body:
        errors["body"] = body
    buttons = [
        f"Fill in the value for button {index}."
        for index, source in (mapping.get("buttons") or {}).items()
        if blank(source)
    ]
    if buttons:
        errors["buttons"] = buttons
    return errors


def resolve_value(source: Mapping[str, Any], contact) -> str:
    """The source's value for ``contact``, else its fallback; whitespace is collapsed because
    Meta rejects parameters with newlines, tabs or long runs of spaces."""
    kind = source.get("source")
    value = source.get("value") or ""
    raw: Any = ""
    if kind == "contact_field" and value in CONTACT_FIELDS:
        raw = getattr(contact, value, "")
    elif kind == "attribute":
        # Case-insensitive: CSV imports lower-case headers, and older campaigns saved "City".
        raw = contact_services.attribute_value(contact.attributes, value)
    elif kind == "static":
        raw = value
    text = "" if raw is None or isinstance(raw, Mapping | list) else " ".join(str(raw).split())
    if not text:
        text = " ".join(str(source.get("fallback") or "").split())
    return text


def resolve_params(mapping: Mapping[str, Any], contact) -> dict[str, Any] | None:
    """``{"body", "header", "buttons"}`` for ``contact``, or None when any value is empty."""
    body = []
    for source in mapping.get("body") or []:
        value = resolve_value(source, contact)
        if not value:
            return None
        body.append(value)
    header = None
    header_source = mapping.get("header")
    if header_source and header_source.get("source") == MEDIA_SOURCE:
        pass  # the same file for everyone, passed to template_content
    elif header_source:
        header = resolve_value(header_source, contact)
        if not header:
            return None
    buttons = {}
    for key, source in (mapping.get("buttons") or {}).items():
        value = resolve_value(source, contact)
        if not value:
            return None
        buttons[str(key)] = value
    return {"body": body, "header": header, "buttons": buttons}


def header_media_id(mapping: Mapping[str, Any] | None) -> str | None:
    """The MediaAsset id of a mapping's uploaded header file, if it uses one."""
    header = (mapping or {}).get("header")
    if isinstance(header, Mapping) and header.get("source") == MEDIA_SOURCE:
        return str(header.get("value") or "").strip() or None
    return None


def template_content(
    template: MessageTemplate, params: Mapping[str, Any], *, header_media=None
) -> TemplateContent:
    """``header_media`` is the campaign's uploaded header file (a MediaAsset), if any."""
    header: str | dict | None = params.get("header")
    if header is not None and template_slots(template).header == HEADER_MEDIA:
        header = {"link": header}  # a public link mapped before files could be uploaded
    buttons = {int(key): value for key, value in (params.get("buttons") or {}).items()}
    return TemplateContent(
        template=template,
        body_params=tuple(params.get("body") or ()),
        header_param=header,
        button_params=buttons or None,
        header_media=header_media,
    )
