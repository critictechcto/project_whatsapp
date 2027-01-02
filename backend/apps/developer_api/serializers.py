import re
import unicodedata

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inbox.models import Message
from common.phone import InvalidPhoneNumber, normalize_e164

from .models import MAX_DAILY_LIMIT, ApiKey, ApiRequest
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
# Bidirectional overrides and isolates: they can make text read differently from what it is.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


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


def has_control_characters(value: str) -> bool:
    """Control characters, line or paragraph separators and bidirectional controls. The joiners
    Indian scripts and emoji need (format characters such as U+200D) are allowed."""
    return any(
        unicodedata.category(char) in ("Cc", "Zl", "Zp") or char in _BIDI_CONTROLS for char in value
    )


def plain_text(value: str) -> str:
    if has_control_characters(value):
        raise serializers.ValidationError("Remove line breaks, tabs and other control characters.")
    return value


# --- Public API ---------------------------------------------------------------------------------


class DeveloperMessageRequestSerializer(serializers.Serializer):
    phone = serializers.CharField(
        max_length=20, help_text="The person's WhatsApp number in E.164, e.g. +919876543210."
    )
    # Optional fields have no ``default``: the generated client types would read a default as
    # "always present". The services read them with ``.get()``.
    name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        help_text="Used for a new contact, or one without a name. Never overwrites a name.",
    )
    template = serializers.CharField(max_length=512, help_text="The approved template's name.")
    language = serializers.CharField(
        max_length=16,
        required=False,
        allow_blank=True,
        help_text="The template's language code; needed when the name has several languages.",
    )
    values = serializers.ListField(
        child=serializers.CharField(max_length=MAX_VALUE_LENGTH, trim_whitespace=False),
        max_length=MAX_VALUES,
        required=False,
        help_text="Body values {{1}}, {{2}}... in order. Plain text.",
    )
    whatsapp_permission = serializers.BooleanField(
        help_text="Must be true: the person agreed to get WhatsApp messages from the business.",
    )
    marketing_permission = serializers.BooleanField(
        required=False,
        help_text="The person agreed to offers and promotions. Required for marketing templates.",
    )
    reference = serializers.RegexField(
        REFERENCE_RE,
        max_length=100,
        help_text=(
            "Your own id for this message (letters, digits, . _ - :). The same reference is "
            "never sent twice within 12 months."
        ),
    )
    from_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Your business number to send from, in E.164. Default: the default number.",
    )

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError({"non_field_errors": ["Send a JSON object."]})
        unknown = sorted(str(key)[:50] for key in data if key not in self.fields)
        if unknown:
            raise serializers.ValidationError({key: ["Unknown field."] for key in unknown[:10]})
        if "whatsapp_permission" not in data:
            raise PermissionRequired()
        for name in ("whatsapp_permission", "marketing_permission"):
            if name in data and not isinstance(data[name], bool):
                if name == "whatsapp_permission":
                    raise PermissionRequired()
                raise serializers.ValidationError({name: ["Send true or false."]})
        return super().to_internal_value(data)

    def validate_phone(self, value: str) -> str:
        return e164(value, "phone")

    def validate_from_number(self, value: str) -> str:
        return e164(value, "from_number") if value else ""

    def validate_name(self, value: str) -> str:
        return plain_text(value)

    def validate_template(self, value: str) -> str:
        return plain_text(value)

    def validate_language(self, value: str) -> str:
        return plain_text(value)

    def validate_whatsapp_permission(self, value):
        if value is not True:
            raise PermissionRequired()
        return value

    def validate_values(self, values: list[str]) -> list[str]:
        for position, value in enumerate(values, start=1):
            if not value.strip():
                raise serializers.ValidationError(f"Value {position} is empty.")
            if has_control_characters(value):
                raise serializers.ValidationError(
                    f"Value {position} has a new line, a tab or another control character, "
                    "which WhatsApp doesn't allow in template values."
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
    category = serializers.CharField(allow_null=True)


class DeveloperMessageAcceptedSerializer(serializers.Serializer):
    id = serializers.UUIDField(help_text="This request's id (also X-Request-Id of the first).")
    reference = serializers.CharField()
    status = serializers.ChoiceField(choices=["accepted"])
    message_id = serializers.UUIDField(allow_null=True)
    message_status = serializers.ChoiceField(
        choices=DEVELOPER_MESSAGE_STATUSES,
        allow_null=True,
        help_text="Queued means accepted, not delivered. Null once the message is deleted.",
    )
    phone = serializers.CharField()
    template = DeveloperMessageTemplateSerializer()
    created_at = serializers.DateTimeField()
    replayed = serializers.BooleanField()


# --- Dashboard ----------------------------------------------------------------------------------


def _name(user) -> str:
    return user.get_full_name() if user is not None else ""


class DeveloperApiKeySerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    created_by_is_member = serializers.SerializerMethodField()
    created_by_is_admin = serializers.SerializerMethodField()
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
            "created_by_is_admin",
            "last_used_at",
            "last_used_ip",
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

    def get_created_by_is_admin(self, api_key) -> bool:
        """The creator is still an owner or admin here (false once they left or were
        demoted: they may still have the key but can no longer manage keys)."""
        return bool(getattr(api_key, "created_by_is_admin", False))

    def get_cancelled_by_name(self, api_key) -> str:
        return _name(api_key.cancelled_by)


class DeveloperApiKeyCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, help_text="Where the key is used, e.g. Website.")

    def validate_name(self, value: str) -> str:
        value = plain_text(value).strip()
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


class DeveloperApiRequestSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    error_code = serializers.SerializerMethodField()
    error_message = serializers.SerializerMethodField()
    message_id = serializers.UUIDField(allow_null=True, read_only=True)
    api_key_id = serializers.UUIDField(allow_null=True, read_only=True)

    class Meta:
        model = ApiRequest
        fields = (
            "id",
            "request_id",
            "created_at",
            "updated_at",
            "reference",
            "api_key_id",
            "key_name",
            "key_prefix",
            "ip",
            "new_ip",
            "user_agent",
            "http_status",
            "duration_ms",
            "count",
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

    @extend_schema_field(serializers.ChoiceField(choices=DEVELOPER_API_REQUEST_STATUSES))
    def get_status(self, row) -> str:
        if row.outcome == ApiRequest.Outcome.REFUSED:
            return "refused"
        return row.message.status if row.message is not None else Message.Status.QUEUED

    # For an accepted request, only a failed message has a reason. A queued message may carry
    # 130429 while it waits after Meta's speed limit (inbox.retry); the contract shows no
    # error until the message has failed.
    def get_error_code(self, row) -> str:
        if row.outcome != ApiRequest.Outcome.REFUSED and row.message is not None:
            failed = row.message.status == Message.Status.FAILED
            return (row.message.error_code or "") if failed else ""
        return row.error_code

    def get_error_message(self, row) -> str:
        if row.outcome != ApiRequest.Outcome.REFUSED and row.message is not None:
            failed = row.message.status == Message.Status.FAILED
            return (row.message.error_message or "") if failed else ""
        return row.error_message


class DeveloperApiSettingsSerializer(serializers.Serializer):
    daily_limit = serializers.IntegerField(
        min_value=1,
        max_value=MAX_DAILY_LIMIT,
        help_text="Accepted API messages allowed in any 24 hours.",
    )
    daily_limit_default = serializers.IntegerField(read_only=True)
    daily_limit_max = serializers.IntegerField(read_only=True)
    accepted_last_24h = serializers.IntegerField(read_only=True)
