"""Campaign API shapes (docs/contracts/wave-2.md). ``FooSerializer`` produces component ``Foo``."""

from rest_framework import serializers

from apps.inbox.serializers import (
    ConversationContactSerializer,
    ConversationPhoneNumberSerializer,
    UserSummarySerializer,
)
from apps.message_templates.models import MessageTemplate

from .schema_enums import (
    AUDIENCE_MATCHES,
    CAMPAIGN_STATUSES,
    HEADER_SOURCE_TYPES,
    RECIPIENT_STATUSES,
    RESEND_FIXES,
    RESEND_LEFT_OUT_REASONS,
    VARIABLE_SOURCE_TYPES,
)

CONTACT_FIELDS = ("name", "phone_e164", "email")
MAX_AUDIENCE_IDS = 5000

# --- Variables and audience -----------------------------------------------------------------


class VariableSourceSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=VARIABLE_SOURCE_TYPES)
    value = serializers.CharField(
        max_length=1024,
        allow_blank=True,
        help_text=(
            "Contact field (name, phone_e164, email), attribute key, or static text. A draft may "
            "leave it blank; launch requires it."
        ),
    )
    fallback = serializers.CharField(
        max_length=1024, allow_blank=True, default="", help_text="Used when the value is empty."
    )

    def validate(self, attrs: dict) -> dict:
        if attrs.get("source") == "contact_field" and attrs.get("value") not in CONTACT_FIELDS:
            raise serializers.ValidationError(
                {"value": [f"Use one of the contact fields: {', '.join(CONTACT_FIELDS)}."]}
            )
        return attrs


class HeaderSourceSerializer(VariableSourceSerializer):
    """A header value; picture, video and document headers take ``{"source": "media", "value":
    <file id from POST /api/v1/inbox/media/>}`` (older campaigns may map a static public link)."""

    source = serializers.ChoiceField(choices=HEADER_SOURCE_TYPES)


class VariableMappingSerializer(serializers.Serializer):
    body = VariableSourceSerializer(many=True, required=False, default=list)
    header = HeaderSourceSerializer(required=False, allow_null=True, default=None)
    buttons = serializers.DictField(
        child=VariableSourceSerializer(),
        required=False,
        default=dict,
        help_text="Button variables keyed by button index ('0', '1', ...).",
    )

    def validate_buttons(self, value: dict) -> dict:
        if any(not str(key).isdigit() for key in value):
            raise serializers.ValidationError("Keys must be button indexes such as '0'.")
        return value


class CampaignAudienceSerializer(serializers.Serializer):
    tag_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=MAX_AUDIENCE_IDS
    )
    match = serializers.ChoiceField(
        choices=AUDIENCE_MATCHES,
        default="any",
        help_text="Contacts with any of the tags, or all of them.",
    )
    contact_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=MAX_AUDIENCE_IDS
    )


# --- Campaigns ------------------------------------------------------------------------------


class CampaignStatsSerializer(serializers.Serializer):
    total = serializers.IntegerField(read_only=True)
    skipped = serializers.IntegerField(read_only=True)
    queued = serializers.IntegerField(read_only=True)
    sent = serializers.IntegerField(read_only=True)
    delivered = serializers.IntegerField(read_only=True)
    read = serializers.IntegerField(read_only=True)
    failed = serializers.IntegerField(read_only=True)
    replied = serializers.IntegerField(read_only=True)


class CostEstimateSerializer(serializers.Serializer):
    currency = serializers.CharField(read_only=True, help_text="Always INR.")
    amount = serializers.DecimalField(max_digits=14, decimal_places=4, read_only=True)
    note = serializers.CharField(read_only=True)


class CampaignTemplateSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    language = serializers.CharField(read_only=True)
    category = serializers.ChoiceField(choices=MessageTemplate.Category.choices, read_only=True)


class CampaignSourceSerializer(serializers.Serializer):
    """The finished campaign a resend draft was made from."""

    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)


class ResendDroppedReasonSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=RESEND_LEFT_OUT_REASONS, read_only=True)
    count = serializers.IntegerField(read_only=True)


class ResendDroppedSerializer(serializers.Serializer):
    total = serializers.IntegerField(read_only=True)
    reasons = ResendDroppedReasonSerializer(many=True, read_only=True)


class CampaignSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=CAMPAIGN_STATUSES, read_only=True)
    template = CampaignTemplateSerializer(read_only=True, source="template_summary")
    phone_number = ConversationPhoneNumberSerializer(read_only=True)
    audience = CampaignAudienceSerializer(read_only=True)
    variable_mapping = VariableMappingSerializer(read_only=True)
    scheduled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    started_at = serializers.DateTimeField(read_only=True, allow_null=True)
    completed_at = serializers.DateTimeField(read_only=True, allow_null=True)
    consent_attested = serializers.BooleanField(read_only=True)
    stats = CampaignStatsSerializer(read_only=True)
    estimated_cost = CostEstimateSerializer(
        read_only=True, allow_null=True, source="estimated_cost_summary"
    )
    last_error = serializers.CharField(read_only=True)
    last_error_code = serializers.CharField(
        read_only=True,
        help_text="Meta's error code when Meta stopped messages; empty otherwise. A problem with "
        "the sending number or account (e.g. 131048 a sending limit, 133010 the number isn't "
        "registered, 131057 maintenance) paused the campaign; 131049 held some back. See "
        "docs/contracts/messaging-limits.md.",
    )
    created_by = UserSummarySerializer(read_only=True)
    resent_from = CampaignSourceSerializer(
        read_only=True,
        allow_null=True,
        help_text="Set on a draft made by resend-failed: the campaign it resends. Never written.",
    )
    resend_error_code = serializers.CharField(
        read_only=True,
        help_text="The one error code a resend was made for; empty for every failed contact, and "
        "on campaigns that aren't resends.",
    )
    resend_dropped = ResendDroppedSerializer(
        read_only=True,
        allow_null=True,
        help_text="A resend's contacts dropped at launch because they no longer qualified.",
    )
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class CampaignWriteSerializer(serializers.Serializer):
    """Create (always a draft) or PATCH a draft/scheduled campaign."""

    name = serializers.CharField(max_length=255)
    template_id = serializers.UUIDField()
    phone_number_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Workspace default number when omitted."
    )
    audience = CampaignAudienceSerializer()
    variable_mapping = VariableMappingSerializer()
    scheduled_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value


class AudienceSkippedSerializer(serializers.Serializer):
    opted_out = serializers.IntegerField(read_only=True)
    not_opted_in = serializers.IntegerField(read_only=True)
    invalid = serializers.IntegerField(read_only=True)


class AudiencePreviewSerializer(serializers.Serializer):
    total = serializers.IntegerField(read_only=True)
    eligible = serializers.IntegerField(read_only=True)
    skipped = AudienceSkippedSerializer(read_only=True)


class LaunchCampaignSerializer(serializers.Serializer):
    consent_attested = serializers.BooleanField(
        help_text="Confirms every recipient agreed to receive these messages. Must be true."
    )
    scheduled_at = serializers.DateTimeField(
        required=False, allow_null=True, help_text="Null or omitted sends now."
    )

    def validate_consent_attested(self, value: bool) -> bool:
        if value is not True:
            raise serializers.ValidationError("Confirm the recipients opted in before launching.")
        return value


class CampaignRecipientSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    contact = ConversationContactSerializer(read_only=True)
    status = serializers.ChoiceField(choices=RECIPIENT_STATUSES, read_only=True)
    skip_reason = serializers.CharField(read_only=True)
    error_code = serializers.CharField(read_only=True)
    message_id = serializers.UUIDField(read_only=True, allow_null=True)
    updated_at = serializers.DateTimeField(read_only=True)


class CampaignFailureReasonSerializer(serializers.Serializer):
    error_code = serializers.CharField(
        read_only=True, help_text="The code stored on the recipients; empty when none was given."
    )
    count = serializers.IntegerField(read_only=True)
    resend_count = serializers.IntegerField(
        read_only=True,
        help_text="How many a resend of this code would include now, over the campaign's family, "
        "the same count as the resend preview; 0 on a campaign that can't be resent.",
    )
    can_resend = serializers.BooleanField(
        read_only=True,
        help_text="Whether a resend of this code has anyone to include now, or an open draft.",
    )
    resend_available_at = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text="131049: when the waiting ones can be resent, while that is still ahead.",
    )
    resend_draft_id = serializers.UUIDField(
        read_only=True,
        allow_null=True,
        help_text="The family's open resend draft for this code: open it instead of a new one.",
    )


class CampaignFailureReasonsSerializer(serializers.Serializer):
    total_failed = serializers.IntegerField(read_only=True)
    reasons = CampaignFailureReasonSerializer(many=True, read_only=True)


# --- Resend to failed contacts (resend.py) --------------------------------------------------


class ResendFailedSerializer(serializers.Serializer):
    error_code = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=64,
        help_text="Resend only the contacts that failed with this code. Omitted or empty: every "
        "failed contact.",
    )


class ResendIncludedSerializer(serializers.Serializer):
    error_code = serializers.CharField(read_only=True)
    count = serializers.IntegerField(read_only=True)
    fix = serializers.ChoiceField(
        choices=RESEND_FIXES,
        allow_blank=True,
        read_only=True,
        help_text="What to fix before launching (payment, template, ...); empty when nothing.",
    )


class ResendLeftOutSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=RESEND_LEFT_OUT_REASONS, read_only=True)
    error_code = serializers.CharField(read_only=True, help_text="Empty for `over_limit`.")
    count = serializers.IntegerField(read_only=True)
    available_at = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text="`wait_24_hours`: when the last of them can be sent again.",
    )


class ResendFailedPreviewSerializer(serializers.Serializer):
    campaign_id = serializers.UUIDField(read_only=True)
    root_campaign_id = serializers.UUIDField(
        read_only=True, help_text="The family's original campaign, which the draft resends."
    )
    error_code = serializers.CharField(read_only=True, allow_null=True)
    failed = serializers.IntegerField(read_only=True, help_text="Failed contacts considered.")
    included = serializers.IntegerField(read_only=True)
    left_out = serializers.IntegerField(read_only=True)
    include = ResendIncludedSerializer(many=True, read_only=True)
    leave_out = ResendLeftOutSerializer(many=True, read_only=True)
    template_problem = serializers.CharField(
        read_only=True, help_text="Why the template can't be sent now; empty when it can."
    )
    header_file_missing = serializers.BooleanField(read_only=True)
    number_disconnected = serializers.BooleanField(
        read_only=True,
        help_text="The family's number can't send now: creating and launching are refused with "
        "409 `resend_number_disconnected`.",
    )
    existing_draft_id = serializers.UUIDField(
        read_only=True,
        allow_null=True,
        help_text="An open draft already made for this campaign and code: creating returns it.",
    )
