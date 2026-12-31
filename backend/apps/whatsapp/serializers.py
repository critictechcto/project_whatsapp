from rest_framework import serializers

from .models import PhoneNumber, WhatsAppBusinessAccount
from .schema_enums import MESSAGING_LIMIT_LEVELS, MESSAGING_LIMIT_STATES

META_ID_REGEX = r"^\d{1,64}$"


class SignupConfigSerializer(serializers.Serializer):
    app_id = serializers.CharField()
    config_id = serializers.CharField()
    graph_api_version = serializers.CharField()


class EmbeddedSignupSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=2048, trim_whitespace=True)
    waba_id = serializers.RegexField(META_ID_REGEX)
    phone_number_id = serializers.RegexField(META_ID_REGEX, required=False, allow_blank=True)
    business_id = serializers.RegexField(META_ID_REGEX, required=False, allow_blank=True)
    coexistence = serializers.BooleanField(default=False)

    def validate(self, attrs):
        if attrs.get("coexistence") and not attrs.get("phone_number_id"):
            raise serializers.ValidationError(
                {"phone_number_id": ["Required when onboarding a WhatsApp Business app number."]}
            )
        return attrs


class PhoneNumberSerializer(serializers.ModelSerializer):
    """Never exposes the registration PIN."""

    class Meta:
        model = PhoneNumber
        fields = (
            "id",
            "waba",
            "phone_number_id",
            "display_phone_number",
            "phone_e164",
            "verified_name",
            "name_status",
            "quality_rating",
            "messaging_limit_tier",
            "throughput_level",
            "platform_type",
            "code_verification_status",
            "meta_status",
            "registration_status",
            "is_coexistence",
            "is_default",
            "last_synced_at",
            "last_error",
            "last_error_code",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class RetryRegistrationSerializer(serializers.Serializer):
    """The PIN is write-only: stored encrypted, never returned or logged."""

    pin = serializers.RegexField(
        r"^\d{6}$",
        required=False,
        allow_blank=True,
        write_only=True,
        help_text=(
            "The number's six-digit two-step verification PIN, when Meta refused ours (error "
            "133005). Sent to Meta; kept only if Meta accepts it."
        ),
        error_messages={"invalid": "Enter the six digits of the number's two-step PIN."},
    )


class WhatsAppBusinessAccountSerializer(serializers.ModelSerializer):
    """Never exposes the access token."""

    phone_numbers = PhoneNumberSerializer(many=True, read_only=True)

    class Meta:
        model = WhatsAppBusinessAccount
        fields = (
            "id",
            "waba_id",
            "business_id",
            "name",
            "currency",
            "timezone_id",
            "message_template_namespace",
            "status",
            "onboarding_status",
            "last_error",
            "subscribed_at",
            "token_expires_at",
            "connected_by",
            "phone_numbers",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


# --- Messaging limit estimate (docs/contracts/messaging-limits.md) ------------------------------


class MessagingLimitNumberSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    display_phone_number = serializers.CharField()
    verified_name = serializers.CharField()


class MessagingLimitFreesUpSerializer(serializers.Serializer):
    until = serializers.DateTimeField(
        help_text="End of an hour from now. `count` customers' 24 hours end before this time."
    )
    count = serializers.IntegerField(min_value=1)


class MessagingLimitPortfolioSerializer(serializers.Serializer):
    key = serializers.CharField(
        help_text="The business portfolio id, or `waba:<account id>` when Meta gave none."
    )
    business_id = serializers.CharField(
        allow_null=True, help_text="Meta business portfolio id; null when unknown."
    )
    limit_tier = serializers.CharField(
        allow_null=True, help_text="Meta's tier string, e.g. `TIER_250`; null when unknown."
    )
    limit = serializers.IntegerField(
        allow_null=True, help_text="Customers per moving 24 hours; null when unlimited or unknown."
    )
    limit_state = serializers.ChoiceField(choices=MESSAGING_LIMIT_STATES)
    used = serializers.IntegerField(
        min_value=0,
        help_text="Estimate: customers messaged from this workspace outside a customer service "
        "window in the last 24 hours.",
    )
    remaining = serializers.IntegerField(
        allow_null=True, min_value=0, help_text="Estimate; null when unlimited or unknown."
    )
    level = serializers.ChoiceField(
        choices=MESSAGING_LIMIT_LEVELS,
        help_text="`nearly_used` from 80% of the limit, `used_up` at the limit.",
    )
    limit_synced_at = serializers.DateTimeField(
        allow_null=True, help_text="When the limit was last read from Meta."
    )
    next_frees_up_at = serializers.DateTimeField(
        allow_null=True, help_text="When the first counted customer's 24 hours end."
    )
    frees_up = MessagingLimitFreesUpSerializer(many=True)
    numbers = MessagingLimitNumberSerializer(many=True)


class MessagingLimitsSerializer(serializers.Serializer):
    generated_at = serializers.DateTimeField()
    portfolios = MessagingLimitPortfolioSerializer(
        many=True, help_text="Empty when no number is connected."
    )
