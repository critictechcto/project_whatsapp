"""Which templates the public API may send, by plan feature and template shape.

The one rule (docs/contracts/developer-api.md, "Plans"): :data:`CATEGORY_FEATURES` maps a
template category to the plan feature it needs (None = every plan). A category missing from it is
refused. The same rule runs at request time and again at dispatch, with the template's category
*then* (Meta can re-categorise a template at any time).
"""

from collections.abc import Mapping
from typing import Any

from rest_framework import exceptions

from apps.billing import entitlements
from apps.inbox import sending
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from common.exceptions import FeatureNotAvailable

Category = MessageTemplate.Category

CATEGORY_FEATURES: dict[str, str | None] = {
    Category.UTILITY: None,  # every plan
    # A loop over the API is a campaign: Marketer, Complete, the trial and the legacy plans.
    Category.MARKETING: entitlements.CAMPAIGNS,
}


class ApiError(exceptions.APIException):
    """An API error with a stable code, a message and optional details."""

    status_code = 400
    default_code = "invalid"

    def __init__(self, message: str | None = None, *, details: Mapping[str, Any] | None = None):
        message = message or str(self.default_detail)
        super().__init__(message)
        if details is not None:
            # The error envelope reads the message from default_detail and details from a dict.
            self.default_detail = message
            self.detail = dict(details)


class TemplateCategoryNotSupported(ApiError):
    default_code = "template_category_not_supported"
    default_detail = (
        "Authentication (one-time code) templates can't be sent with the UpChatz API yet."
    )


class TemplateNotSupported(ApiError):
    default_code = "template_not_supported"
    default_detail = "This template needs something the UpChatz API can't send yet."


class MarketingPermissionRequired(ApiError):
    default_code = "marketing_permission_required"
    default_detail = (
        "This is a marketing template. Send it only to people who agreed to offers from you, "
        "with marketing_permission: true."
    )


class TemplateNowMarketing(sending.SendPolicyError):
    """At dispatch: Meta re-categorised the template as marketing after the request was
    accepted, and the plan or the request doesn't allow marketing."""

    default_code = "template_now_marketing"
    default_detail = "Meta now treats this template as marketing."


MARKETING_FEATURE_MESSAGE = (
    "Marketing templates can be sent with the API on plans with campaigns (Marketer or "
    "Complete). Use a utility template, or change your plan."
)
NOW_MARKETING_PLAN = (
    "Meta now treats this template as marketing. Your plan sends only utility templates with "
    "the API: use a utility template or change to a plan with campaigns."
)
NOW_MARKETING_PERMISSION = (
    "Meta now treats this template as marketing. It goes only to people who agreed to offers: "
    "send it again with marketing_permission: true if they did, or use a utility template."
)


def feature_not_available(feature: str, message: str) -> FeatureNotAvailable:
    exc = FeatureNotAvailable(message)
    exc.default_detail = message
    exc.detail = {"feature": feature}
    return exc


def check_category(workspace, category: str, *, marketing_permission: bool) -> None:
    """At request time: the plan rule, then the marketing permission."""
    if category not in CATEGORY_FEATURES:
        raise TemplateCategoryNotSupported()
    feature = CATEGORY_FEATURES[category]
    if feature is not None and not entitlements.has_feature(workspace, feature):
        raise feature_not_available(feature, MARKETING_FEATURE_MESSAGE)
    if category == Category.MARKETING and not marketing_permission:
        raise MarketingPermissionRequired()


def check_category_at_dispatch(
    workspace, accepted_category: str, category: str, *, marketing_permission: bool
) -> None:
    """At dispatch, with the template's category now: the same rule as at request time. A
    template that became marketing gets Meta's wording, naming the plan rule or the permission."""
    try:
        check_category(workspace, category, marketing_permission=marketing_permission)
    except FeatureNotAvailable as exc:
        message = NOW_MARKETING_PLAN if category != accepted_category else str(exc.default_detail)
        raise TemplateNowMarketing(message) from exc
    except MarketingPermissionRequired as exc:
        raise TemplateNowMarketing(NOW_MARKETING_PERMISSION) from exc
    except TemplateCategoryNotSupported as exc:
        raise TemplateNowMarketing(
            f"Meta now treats this template as {category.lower()}, which the UpChatz API "
            "can't send."
        ) from exc


# --- Template shape ----------------------------------------------------------------------------


def _components(template: MessageTemplate) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for component in template.components or ():
        if isinstance(component, Mapping) and isinstance(component.get("type"), str):
            result.setdefault(component["type"].upper(), component)
    return result


def _variable_count(text: Any) -> int:
    from apps.message_templates.validators import variable_count

    return variable_count(text if isinstance(text, str) else "")


_HEADER_FILES = {"IMAGE": "a picture", "VIDEO": "a video", "DOCUMENT": "a document"}


def shape_problem(template: MessageTemplate) -> str | None:
    """Why the API (body values only in v1) can't send ``template``, or None."""
    if problem := template_services.send_problem(template):
        return problem
    components = _components(template)
    header = components.get("HEADER")
    if header is not None:
        header_format = str(header.get("format") or "TEXT").upper()
        if header_format in _HEADER_FILES:
            return (
                f"This template's header needs {_HEADER_FILES[header_format]}, which the API "
                "can't send yet. Use a template with a text header or no header."
            )
        if header_format == "TEXT" and _variable_count(header.get("text")):
            return (
                "This template's header has a variable, which the API can't fill yet. Use a "
                "template whose variables are all in the body."
            )
        if header_format != "TEXT":
            return "This template's header can't be sent with the API yet."
    buttons = (components.get("BUTTONS") or {}).get("buttons")
    for button in buttons if isinstance(buttons, list) else ():
        if not isinstance(button, Mapping):
            continue
        kind = str(button.get("type", "")).upper()
        if kind == "URL" and _variable_count(button.get("url")):
            return (
                "This template has a website button with a variable, which the API can't fill "
                "yet. Use a button with a fixed link."
            )
        if kind == "COPY_CODE":
            return "This template has a copy-code button, which the API can't fill yet."
        if kind == "OTP":
            return "One-time code buttons can't be sent with the API."
    return None


def body_variable_count(template: MessageTemplate) -> int:
    return _variable_count((_components(template).get("BODY") or {}).get("text"))
