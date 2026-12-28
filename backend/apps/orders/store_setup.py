"""Store settings changes, the setup checklist and starter templates
(docs/contracts/wave-3-commerce.md, "Store")."""

import copy
import re
from dataclasses import dataclass

from django.apps import apps as django_apps
from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.billing import entitlements
from apps.catalog.models import Product
from apps.catalog.services import connected_catalog
from apps.inbox import sending
from apps.inbox.models import MediaAsset
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from apps.payments import services as payment_services
from apps.whatsapp.models import PhoneNumber

from .exceptions import CatalogNotConnected, CommerceNotEnabled
from .models import StoreSettings
from .store import get_store_settings, store_phone_number

SIMPLE_FIELDS = (
    "shop_mode",
    "store_name",
    "welcome_message",
    "order_prefix",
    "min_order_paise",
    "shipping_fee_paise",
    "free_shipping_above_paise",
    "cod_enabled",
    "cod_fee_paise",
    "cod_max_order_paise",
    "support_message",
    "powered_by_footer",
    "pay_at_shop_enabled",
    "booking_days",
    "booking_windows",
    "booking_days_ahead",
    "booking_reminder_hours",
    "booking_day_before_reminder",
    "booking_cancellation_policy",
)
STRIPPED_FIELDS = ("store_name", "order_prefix", "booking_cancellation_policy")

# Body variables each notification fills (notifications.template_params).
TEMPLATE_PARAM_COUNTS = {
    "confirmed": 4,
    "packed": 2,
    "shipped": 5,
    "delivered": 2,
    "cancelled": 3,
    "payment_reminder": 4,
    "booking_confirmed": 4,
    "booking_cancelled": 3,
    "booking_reminder": 5,
}
# Flat StoreSettings API fields for the booking templates -> notification key.
BOOKING_TEMPLATE_API_FIELDS = {
    "booking_confirmed_template_id": "booking_confirmed",
    "booking_cancelled_template_id": "booking_cancelled",
    "booking_reminder_template_id": "booking_reminder",
}
BOOKING_CHECKLIST_NOTIFICATIONS = ("booking_confirmed", "booking_cancelled", "booking_reminder")
# Status updates the checklist expects templates for (payment reminders are optional).
CHECKLIST_NOTIFICATIONS = ("confirmed", "packed", "shipped", "delivered", "cancelled")
_VARIABLE_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")

STARTER_LANGUAGE = "en"


@dataclass(frozen=True, slots=True)
class StarterTemplate:
    notification: str
    name: str
    body: str
    examples: tuple[str, ...]
    # QUICK_REPLY button texts; each send passes the reply id payloads (notifications).
    quick_replies: tuple[str, ...] = ()


STARTER_TEMPLATES = (
    StarterTemplate(
        "confirmed",
        "upc_order_confirmed",
        "Hi {{1}}, thank you for your order {{2}}. Total: {{3}}. Payment: {{4}}. "
        "We will message you when it ships.",
        ("Asha", "SS-1001", "₹1,450.00", "Paid online"),
    ),
    StarterTemplate(
        "packed",
        "upc_order_packed",
        "Hi {{1}}, your order {{2}} is packed and will be shipped soon.",
        ("Asha", "SS-1001"),
    ),
    StarterTemplate(
        "shipped",
        "upc_order_shipped",
        "Hi {{1}}, your order {{2}} has shipped with {{3}}. AWB: {{4}}. Track it here: {{5}}. "
        "Thank you for shopping with us.",
        ("Asha", "SS-1001", "Delhivery", "1234567890", "https://www.delhivery.com/track"),
    ),
    StarterTemplate(
        "delivered",
        "upc_order_delivered",
        "Hi {{1}}, your order {{2}} has been delivered. Thank you for shopping with us.",
        ("Asha", "SS-1001"),
    ),
    StarterTemplate(
        "cancelled",
        "upc_order_cancelled",
        "Hi {{1}}, your order {{2}} has been cancelled. Reason: {{3}}. "
        "Reply to this message if you have any questions.",
        ("Asha", "SS-1001", "Out of stock"),
    ),
    StarterTemplate(
        "payment_reminder",
        "upc_payment_reminder",
        "Hi {{1}}, your order {{2}} for {{3}} is waiting for payment. Pay here: {{4}}. "
        "Please ignore this message if you have already paid.",
        ("Asha", "SS-1001", "₹1,450.00", "https://rzp.io/i/example"),
    ),
    StarterTemplate(
        "booking_confirmed",
        "upc_booking_confirmed",
        "Hi {{1}}, your booking {{2}} for {{3}} is confirmed for {{4}}. "
        "Reply to this message if you need to change it.",
        ("Asha", "SS-1001", "Haircut", "Mon 20 Oct, 10:30 AM"),
    ),
    StarterTemplate(
        "booking_cancelled",
        "upc_booking_cancelled",
        "Hi {{1}}, your booking {{2}} has been cancelled. Reason: {{3}}. "
        "Reply to this message if you have any questions.",
        ("Asha", "SS-1001", "The shop is closed that day"),
    ),
    StarterTemplate(
        "booking_reminder",
        "upc_booking_reminder",
        "Hi {{1}}, this is a reminder of your booking {{2}} for {{3}} at {{4}}. {{5}} "
        "Tap a button below to let us know if you are coming.",
        (
            "Asha",
            "SS-1001",
            "Haircut",
            "Mon 20 Oct, 10:30 AM",
            "Pay at the shop after your service: ₹499.00.",
        ),
        quick_replies=("I'll be there", "Change time", "Cancel booking"),
    ),
)


def template_field(notification: str) -> str:
    """The StoreSettings template FK field for an order or booking notification key."""
    return (
        StoreSettings.NOTIFICATION_TEMPLATE_FIELDS.get(notification)
        or StoreSettings.BOOKING_TEMPLATE_FIELDS[notification]
    )


# --- Settings -----------------------------------------------------------------------------------


def update_store_settings(workspace, data: dict) -> StoreSettings:
    """Apply validated ``StoreSettingsSerializer`` data (partial)."""
    with transaction.atomic():
        store_settings = StoreSettings.objects.select_for_update().get(
            pk=get_store_settings(workspace).pk
        )
        was_enabled = store_settings.enabled
        changed: set[str] = set()
        for field in SIMPLE_FIELDS:
            if field in data:
                value = data[field]
                if field in STRIPPED_FIELDS:
                    value = (value or "").strip()
                setattr(store_settings, field, value)
                changed.add(field)
        if "menu_keywords" in data:
            store_settings.menu_keywords = _unique(
                keyword.strip().lower() for keyword in data["menu_keywords"]
            )
            changed.add("menu_keywords")
        if "serviceable_pincodes" in data:
            store_settings.serviceable_pincodes = _unique(data["serviceable_pincodes"])
            changed.add("serviceable_pincodes")
        if "phone_number_id" in data:
            store_settings.phone_number = _workspace_number(workspace, data["phone_number_id"])
            changed.add("phone_number")
        if "notification_templates" in data:
            changed |= _apply_templates(workspace, store_settings, data["notification_templates"])
        booking_templates = {
            notification: data[api_field]
            for api_field, notification in BOOKING_TEMPLATE_API_FIELDS.items()
            if api_field in data
        }
        if booking_templates:
            changed |= _apply_templates(workspace, store_settings, booking_templates, flat=True)
        touched = set(data.get("notification_header_media") or {})
        touched |= set(data.get("notification_templates") or {}) | set(booking_templates)
        if touched:
            changed |= _apply_header_media(
                workspace, store_settings, data.get("notification_header_media") or {}, touched
            )
        if "enabled" in data:
            store_settings.enabled = data["enabled"]
            changed.add("enabled")

        if store_settings.enabled and not was_enabled:
            _check_can_enable(workspace, store_settings)
        catalog_check = "shop_mode" in data or "phone_number_id" in data
        if (
            catalog_check
            and store_settings.shop_mode == StoreSettings.ShopMode.NATIVE_CATALOG
            and connected_catalog(workspace, store_phone_number(store_settings)) is None
        ):
            raise CatalogNotConnected()
        if changed:
            store_settings.save(update_fields=[*sorted(changed), "updated_at"])
    return store_settings


def _unique(values) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _workspace_number(workspace, phone_number_id) -> PhoneNumber | None:
    if phone_number_id is None:
        return None
    number = (
        PhoneNumber.objects.select_related("waba")
        .filter(workspace=workspace, pk=phone_number_id)
        .first()
    )
    if number is None:
        raise ValidationError({"phone_number_id": ["Choose a WhatsApp number of this workspace."]})
    return number


def body_variable_count(template: MessageTemplate) -> int:
    for component in template.components or []:
        if isinstance(component, dict) and str(component.get("type", "")).upper() == "BODY":
            return len(set(_VARIABLE_RE.findall(str(component.get("text", "")))))
    return 0


PICK_ANOTHER = "Pick another template."
# Template FK field -> the API key whose body variables it fills (a changed booking time reuses
# the confirmation, the day-before reminder the reminder).
NOTIFICATION_BY_FIELD = {template_field(key): key for key in TEMPLATE_PARAM_COUNTS}


def _unfillable_part(template: MessageTemplate) -> str | None:
    """A part of the template the store has no value for, in words. The store fills body
    variables, the header file and the reminders' quick-reply buttons; nothing else."""
    for component in template.components or []:
        if not isinstance(component, dict):
            continue
        kind = str(component.get("type", "")).upper()
        text_header = kind == "HEADER" and str(component.get("format") or "TEXT").upper() == "TEXT"
        if text_header and _VARIABLE_RE.search(str(component.get("text", ""))):
            return "a header variable"
        if kind != "BUTTONS" or not isinstance(component.get("buttons"), list):
            continue
        for button in component["buttons"]:
            button_type = str(button.get("type", "")).upper() if isinstance(button, dict) else ""
            if button_type == "URL" and _VARIABLE_RE.search(str(button.get("url", ""))):
                return "a website button with a variable"
            if button_type == "COPY_CODE":
                # No offer code is kept per update: order updates aren't offers.
                return "an offer code button"
    return None


def template_problem(template: MessageTemplate, notification: str) -> str | None:
    """Why the store can't send ``template`` for ``notification`` (an API key: ``confirmed``,
    ``booking_reminder``...), or None. Checked when a template is mapped, before each send, and
    for saved mappings on every read (``notification_template_problems``), so a template edited
    at Meta after it was mapped shows up too."""
    if problem := template_services.send_problem(template):
        return f"{problem} {PICK_ANOTHER}"
    expected = TEMPLATE_PARAM_COUNTS[notification]
    if (found := body_variable_count(template)) != expected:
        return (
            f"This update fills {expected} body variables, but the template has {found}. "
            f"{PICK_ANOTHER}"
        )
    if part := _unfillable_part(template):
        return f"This template has {part} the store can't fill. {PICK_ANOTHER}"
    # Anything else build_send_components needs (the safety net for shapes not named above).
    probe = copy.copy(template)
    probe.status = MessageTemplate.Status.APPROVED
    media_header = sending.template_header_format(template) in sending.HEADER_MEDIA_KINDS
    try:
        template_services.build_send_components(
            probe, body_params=["x"] * expected, header_param={"id": "x"} if media_header else None
        )
    except ValidationError:
        return f"This template needs values the store can't fill. {PICK_ANOTHER}"
    return None


def notification_template_problems(store_settings: StoreSettings) -> dict[str, str]:
    """Mapped updates whose template the store can't send, with what to do (read-only API)."""
    ids = {
        key: getattr(store_settings, f"{template_field(key)}_id") for key in TEMPLATE_PARAM_COUNTS
    }
    templates = MessageTemplate.objects.in_bulk([pk for pk in ids.values() if pk])
    problems = {}
    for key, pk in ids.items():
        template = templates.get(pk) if pk else None
        if template is not None and (problem := template_problem(template, key)):
            problems[key] = problem
    return problems


def _apply_header_media(
    workspace, store_settings: StoreSettings, files: dict, touched: set[str]
) -> set[str]:
    """Map uploaded header files to updates whose template has a picture, video or document
    header. Every touched update with such a template needs a file of the header's kind; a file
    left for a template without one is dropped."""
    current = dict(store_settings.template_header_media or {})
    errors = {}
    for notification in sorted(touched):
        if notification not in StoreSettings.HEADER_MEDIA_NOTIFICATIONS:
            continue
        field = template_field(notification)
        template = getattr(store_settings, field)
        needs_file = (
            template is not None
            and sending.template_header_format(template) in sending.HEADER_MEDIA_KINDS
        )
        asset_id = files.get(notification, current.get(field))
        if not needs_file:
            current.pop(field, None)
            continue
        if not asset_id:
            errors[notification] = [
                "Add the picture, video or document for this template's header."
            ]
            continue
        asset = MediaAsset.objects.filter(workspace=workspace, pk=asset_id).first()
        if asset is None:
            errors[notification] = ["The header file wasn't found. Upload it again."]
            continue
        try:
            sending.check_header_media(workspace, template, asset)
        except ValidationError as exc:
            errors[notification] = [str(message) for message in exc.detail["header_media_id"]]
            continue
        current[field] = str(asset.pk)
    if errors:
        raise ValidationError({"notification_header_media": errors})
    if current == (store_settings.template_header_media or {}):
        return set()
    store_settings.template_header_media = current or None
    return {"template_header_media"}


def _apply_templates(
    workspace, store_settings: StoreSettings, mapping: dict, *, flat: bool = False
) -> set[str]:
    """Map templates to notifications. ``flat`` reports errors on the booking API fields
    (``booking_confirmed_template_id``...) instead of inside ``notification_templates``."""
    number = store_phone_number(store_settings)
    changed, errors = set(), {}
    for notification, template_id in mapping.items():
        field = template_field(notification)
        if template_id is None:
            setattr(store_settings, field, None)
            changed.add(field)
            continue
        template = MessageTemplate.objects.filter(workspace=workspace, pk=template_id).first()
        if template is None:
            errors[notification] = ["Choose a message template of this workspace."]
            continue
        if number is not None and template.waba_id != number.waba_id:
            errors[notification] = [
                "Choose a template from the store number's WhatsApp Business Account."
            ]
            continue
        # A mapping saved before (shown in notification_template_problems) doesn't block saving
        # the other updates: the dashboard sends every row on each save.
        unchanged = getattr(store_settings, f"{field}_id") == template.pk
        if not unchanged and (problem := template_problem(template, notification)):
            errors[notification] = [problem]
            continue
        setattr(store_settings, field, template)
        changed.add(field)
    if errors:
        if flat:
            raise ValidationError(
                {f"{template_field(key)}_id": messages for key, messages in errors.items()}
            )
        raise ValidationError({"notification_templates": errors})
    return changed


def _check_can_enable(workspace, store_settings: StoreSettings) -> None:
    missing = []
    if not entitlements.has_feature(workspace, entitlements.COMMERCE):
        missing.append("a plan that includes selling on WhatsApp")
    if not Product.objects.filter(workspace=workspace, is_active=True).exists():
        missing.append("at least one active product")
    number = store_phone_number(store_settings)
    if number is None or not template_services.is_connected(number.waba):
        missing.append("a connected WhatsApp number")
    if missing:
        raise CommerceNotEnabled(f"To turn on the store, add {_join(missing)}.")


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


# --- Checklist ----------------------------------------------------------------------------------


def _item(key: str, done: bool, detail: str) -> dict:
    return {"key": key, "done": bool(done), "detail": detail}


def _alert_recipient_verified(workspace) -> bool:
    """Read through the app registry: seller_alerts is not an allowed import for orders."""
    try:
        model = django_apps.get_model("seller_alerts", "AlertRecipient")
    except LookupError:
        return False
    return model.objects.filter(workspace=workspace, status="verified").exists()


def checklist(workspace) -> dict:
    store_settings = get_store_settings(workspace)
    items = []

    number = store_phone_number(store_settings)
    connected = number is not None and template_services.is_connected(number.waba)
    if connected:
        detail = f"Your store uses {number.display_phone_number}."
    elif number is not None:
        detail = f"Reconnect {number.display_phone_number} to sell on WhatsApp."
    else:
        detail = "Connect a WhatsApp number."
    items.append(_item("whatsapp_connected", connected, detail))

    products = Product.objects.filter(workspace=workspace, is_active=True).count()
    detail = (
        f"{products} active product{'s' if products != 1 else ''}."
        if products
        else "Add at least one active product."
    )
    items.append(_item("products_added", products > 0, detail))

    online = payment_services.online_payments_ready(workspace)
    cod = store_settings.cod_enabled
    if online and cod:
        detail = "Online payments and cash on delivery are on."
    elif online:
        detail = "Online payments are on."
    elif cod:
        detail = "Cash on delivery is on. Add your payment gateway keys to accept online payments."
    else:
        detail = "Add your payment gateway keys or turn on cash on delivery."
    items.append(_item("payments_configured", online or cod, detail))

    template_ids = [
        getattr(store_settings, f"{StoreSettings.NOTIFICATION_TEMPLATE_FIELDS[key]}_id")
        for key in CHECKLIST_NOTIFICATIONS
    ]
    approved = MessageTemplate.objects.filter(
        workspace=workspace,
        pk__in=[pk for pk in template_ids if pk],
        status=MessageTemplate.Status.APPROVED,
    ).count()
    total = len(CHECKLIST_NOTIFICATIONS)
    detail = (
        "Order update templates are approved."
        if approved == total
        else f"{approved} of {total} order update templates are mapped and approved."
    )
    items.append(_item("order_templates_ready", approved == total, detail))

    if Product.objects.filter(
        workspace=workspace, is_active=True, kind=Product.Kind.SERVICE
    ).exists():
        booking_ids = [
            getattr(store_settings, f"{template_field(key)}_id")
            for key in BOOKING_CHECKLIST_NOTIFICATIONS
        ]
        approved = MessageTemplate.objects.filter(
            workspace=workspace,
            pk__in=[pk for pk in booking_ids if pk],
            status=MessageTemplate.Status.APPROVED,
        ).count()
        total = len(BOOKING_CHECKLIST_NOTIFICATIONS)
        detail = (
            "Booking update templates are approved."
            if approved == total
            else f"{approved} of {total} booking update templates are mapped and approved."
        )
        items.append(_item("booking_templates", approved == total, detail))

    verified = _alert_recipient_verified(workspace)
    detail = (
        "Order alerts reach a verified number."
        if verified
        else "Verify a WhatsApp number for order alerts."
    )
    items.append(_item("alert_number_verified", verified, detail))

    detail = "Your store is live." if store_settings.enabled else "Turn on the store."
    items.append(_item("store_enabled", store_settings.enabled, detail))
    return {"items": items}


# --- Starter templates --------------------------------------------------------------------------


def starter_components(starter: StarterTemplate) -> list[dict]:
    components = [
        {
            "type": "BODY",
            "text": starter.body,
            "example": {"body_text": [list(starter.examples)]},
        }
    ]
    if starter.quick_replies:
        components.append(
            {
                "type": "BUTTONS",
                "buttons": [
                    {"type": "QUICK_REPLY", "text": text} for text in starter.quick_replies
                ],
            }
        )
    return components


def _ensure_starter(waba, starter: StarterTemplate, *, user=None) -> tuple[MessageTemplate, bool]:
    """The ``starter`` template in ``waba``, created and submitted when missing (a draft left by an
    earlier failed attempt is submitted). True when it was submitted now."""
    template = MessageTemplate.objects.filter(
        waba=waba, name=starter.name, language=STARTER_LANGUAGE
    ).first()
    if template is None:
        template = template_services.create_draft(
            workspace=waba.workspace,
            waba=waba,
            name=starter.name,
            language=STARTER_LANGUAGE,
            category=MessageTemplate.Category.UTILITY,
            components=starter_components(starter),
            created_by=user,
        )
    if template.status == MessageTemplate.Status.DRAFT:
        return template_services.submit(template), True
    return template, False


def create_starter_templates(workspace, *, user=None) -> dict:
    """Create the missing ``upc_*`` templates in the store number's WABA (UTILITY, ``en``), submit
    them for review and map them to notifications that have no template yet.

    A template left as a draft by an earlier failed attempt is submitted and counted as created.
    """
    store_settings = get_store_settings(workspace)
    number = store_phone_number(store_settings)
    if number is None or not template_services.is_connected(number.waba):
        raise template_services.WabaNotConnected(
            "Connect the store's WhatsApp number to create order templates."
        )
    waba = number.waba
    created, existing = [], []
    for starter in STARTER_TEMPLATES:
        template, submitted = _ensure_starter(waba, starter, user=user)
        (created if submitted else existing).append(starter.name)
        field = template_field(starter.notification)
        if getattr(store_settings, f"{field}_id") is None:
            setattr(store_settings, field, template)
            store_settings.save(update_fields=[field, "updated_at"])
    return {"created": created, "existing": existing}


# --- Default templates --------------------------------------------------------------------------

# Notifications that fall back to their starter template when the seller mapped none.
DEFAULT_TEMPLATE_NOTIFICATIONS = ("payment_reminder",)


def _starter_for(notification: str) -> StarterTemplate:
    return next(starter for starter in STARTER_TEMPLATES if starter.notification == notification)


def default_template(waba_id, notification: str) -> MessageTemplate | None:
    """The approved starter template for ``notification`` in the WABA, used when no template is
    mapped; None for notifications without a default."""
    if notification not in DEFAULT_TEMPLATE_NOTIFICATIONS:
        return None
    return MessageTemplate.objects.filter(
        waba_id=waba_id,
        name=_starter_for(notification).name,
        language=STARTER_LANGUAGE,
        status=MessageTemplate.Status.APPROVED,
    ).first()


def needs_default_template(store_settings: StoreSettings, waba_id, notification: str) -> bool:
    """No template is mapped for ``notification`` and its starter template was never submitted
    to the WABA (a missing one or a leftover draft)."""
    if getattr(store_settings, f"{template_field(notification)}_id") is not None:
        return False
    return (
        not MessageTemplate.objects.filter(
            waba_id=waba_id, name=_starter_for(notification).name, language=STARTER_LANGUAGE
        )
        .exclude(status=MessageTemplate.Status.DRAFT)
        .exists()
    )


def ensure_default_template(waba, notification: str) -> MessageTemplate | None:
    """Create and submit the starter template for ``notification`` in ``waba`` when it's missing.
    Mappings are left alone: an unmapped notification falls back to it once Meta approves it.
    None when the WABA isn't connected."""
    if not template_services.is_connected(waba):
        return None
    template, _ = _ensure_starter(waba, _starter_for(notification))
    return template
