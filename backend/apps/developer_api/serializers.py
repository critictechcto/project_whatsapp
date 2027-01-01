import re

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inbox.models import Message
from common.phone import InvalidPhoneNumber, normalize_e164

from .models import ApiKey, ApiRequest
from .policy import ApiError
from .schema_enums import (
    DEVELOPER_API_KEY_STATUSES,
    DEVELOPER_API_REQUEST_STATUSES,
    DEVELOPER_MESSAGE_STATUSES,
)

E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
REFERENCE_RE = r"^[A-Za-z0-9._:-]{1,100}$"
MAX_VALUES = 50
MAX_VALUE_LENGTH = 1024


class InvalidPhone(ApiError):
    default_code = "invalid_phone"
    default_detail = (
        "Send the phone number in E.164 form: +, the country code and the number, digits only "
        "(for example +919876543210)."
    )


class PermissionRequired(ApiError):
    default_code = "permission_required"
    default_detail = (
        "Send whatsapp_permission: true, and only for people who agreed to get WhatsApp messages "
        "from your business."
    )


def e164(value: str, field: str) -> str:
    """``value`` if it is a valid E.164 number; the country code is never guessed."""
    value = (value or "").strip()
    if not E164_RE.fullmatch(value):
        raise InvalidPhone(details={"field": field})
    try:
        normalized = normalize_e164(value)
    except InvalidPhoneNumber:
        raise InvalidPhone(
            f"{field} isn't a valid phone number. Check the country code and the number.",
            details={"field": field},
        ) from None
    if normalized != value:
        raise InvalidPhone(details={"field": field})
    return value


# --- Public API ---------------------------------------------------------------------------------


class DeveloperMessageRequestSerializer(serializers.Serializer):
    phone = serializers.CharField(
        max_length=20, help_text="The person's WhatsApp number in E.164, e.g. +919876543210."
    )
    name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        default="",
        help_text="Used for a new contact, or one without a name. Never overwrites a name.",
    )
    template = serializers.CharField(max_length=512, help_text="The approved template's name.")
    language = serializers.CharField(
        max_length=16,
        required=False,
        allow_blank=True,
        default="",
        help_text="The template's language code; needed when the name has several languages.",
    )
    values = serializers.ListField(
        child=serializers.CharField(max_length=MAX_VALUE_LENGTH, trim_whitespace=False),
        max_length=MAX_VALUES,
        required=False,
        default=list,
        help_text="Body values {{1}}, {{2}}... in order.",
    )
    whatsapp_permission = serializers.BooleanField(
        required=False,
        allow_null=True,
        default=None,
        help_text="Must be true: the person agreed to get WhatsApp messages from the business.",
    )
    marketing_permission = serializers.BooleanField(
        required=False,
        default=False,
        help_text="The person agreed to offers and promotions. Required for marketing templates.",
    )
    reference = serializers.RegexField(
        REFERENCE_RE,
        max_length=100,
        help_text=(
            "Your own id for this message (letters, digits, . _ - :). Sending the same "
            "reference again never sends a second message."
        ),
    )
    from_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        default="",
        help_text="Your business number to send from, in E.164. Default: the default number.",
    )

    def validate_phone(self, value: str) -> str:
        return e164(value, "phone")

    def validate_from_number(self, value: str) -> str:
        return e164(value, "from_number") if value else ""

    def validate_whatsapp_permission(self, value):
        if value is not True:
            raise PermissionRequired()
        return value

    def validate_values(self, values: list[str]) -> list[str]:
        for position, value in enumerate(values, start=1):
            if not value.strip():
                raise serializers.ValidationError(f"Value {position} is empty.")
            if "\n" in value or "\r" in value or "\t" in value:
                raise serializers.ValidationError(
                    f"Value {position} has a new line or a tab, which WhatsApp doesn't allow "
                    "in template values."
                )
            if "     " in value:
                raise serializers.ValidationError(
                    f"Value {position} has more than 4 spaces in a row, which WhatsApp doesn't "
                    "allow in template values."
                )
        return values


class DeveloperMessageTemplateSerializer(serializers.Serializer):
    name = serializers.CharField()
    language = serializers.CharField()
    category = serializers.CharField()


class DeveloperMessageAcceptedSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="request.id")
    reference = serializers.CharField(source="request.reference")
    status = serializers.SerializerMethodField()
    message_status = serializers.SerializerMethodField()
    phone = serializers.CharField(source="request.phone_e164")
    template = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(source="request.created_at")
    replayed = serializers.BooleanField()

    @extend_schema_field(serializers.ChoiceField(choices=["accepted"]))
    def get_status(self, result) -> str:
        return "accepted"

    @extend_schema_field(serializers.ChoiceField(choices=DEVELOPER_MESSAGE_STATUSES))
    def get_message_status(self, result) -> str:
        message = result.request.message
        return message.status if message is not None else Message.Status.QUEUED

    @extend_schema_field(DeveloperMessageTemplateSerializer)
    def get_template(self, result) -> dict:
        row = result.request
        return DeveloperMessageTemplateSerializer(
            {
                "name": row.template_name,
                "language": row.template_language,
                "category": row.template_category,
            }
        ).data


# --- Dashboard ----------------------------------------------------------------------------------


def _name(user) -> str:
    return user.get_full_name() if user is not None else ""


class DeveloperApiKeySerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    created_by_is_member = serializers.SerializerMethodField()
    cancelled_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ApiKey
        fields = (
            "id",
            "name",
            "prefix",
            "status",
            "created_at",
            "created_by_name",
            "created_by_is_member",
            "last_used_at",
            "cancelled_at",
            "cancelled_by_name",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.ChoiceField(choices=DEVELOPER_API_KEY_STATUSES))
    def get_status(self, api_key) -> str:
        return "active" if api_key.cancelled_at is None else "cancelled"

    def get_created_by_name(self, api_key) -> str:
        return _name(api_key.created_by)

    def get_created_by_is_member(self, api_key) -> bool:
        return bool(getattr(api_key, "created_by_is_member", False))

    def get_cancelled_by_name(self, api_key) -> str:
        return _name(api_key.cancelled_by)


class DeveloperApiKeyCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, help_text="Where the key is used, e.g. Website.")

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the key a name.")
        return value


class DeveloperApiKeyCreatedSerializer(DeveloperApiKeySerializer):
    key = serializers.SerializerMethodField()

    class Meta(DeveloperApiKeySerializer.Meta):
        fields = (*DeveloperApiKeySerializer.Meta.fields, "key")
        read_only_fields = fields

    def get_key(self, api_key) -> str:
        """The full key. Returned only in this response; UpChatz can't show it again."""
        return self.context["secret"]


def mask_phone(phone: str) -> str:
    """``+919876543210`` → ``+9198******10``."""
    if not phone:
        return ""
    if len(phone) <= 6:
        return phone[:2] + "*" * (len(phone) - 2)
    return phone[:5] + "*" * (len(phone) - 7) + phone[-2:]


class DeveloperApiRequestSerializer(serializers.ModelSerializer):
    phone_masked = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    error_code = serializers.SerializerMethodField()
    error_message = serializers.SerializerMethodField()
    message_id = serializers.UUIDField(allow_null=True, read_only=True)

    class Meta:
        model = ApiRequest
        fields = (
            "id",
            "created_at",
            "reference",
            "key_name",
            "phone_masked",
            "template_name",
            "template_language",
            "template_category",
            "outcome",
            "status",
            "error_code",
            "error_message",
            "message_id",
        )
        read_only_fields = fields

    def get_phone_masked(self, row) -> str:
        return mask_phone(row.phone_e164)

    @extend_schema_field(serializers.ChoiceField(choices=DEVELOPER_API_REQUEST_STATUSES))
    def get_status(self, row) -> str:
        if row.outcome == ApiRequest.Outcome.REFUSED:
            return "refused"
        return row.message.status if row.message is not None else Message.Status.QUEUED

    def get_error_code(self, row) -> str:
        if row.outcome == ApiRequest.Outcome.ACCEPTED and row.message is not None:
            return row.message.error_code or ""
        return row.error_code

    def get_error_message(self, row) -> str:
        if row.outcome == ApiRequest.Outcome.ACCEPTED and row.message is not None:
            return row.message.error_message or ""
        return row.error_message
