"""Contract enum names for campaigns (docs/contracts/wave-2.md). Values only; no model imports."""

CAMPAIGN_STATUSES = (
    "draft",
    "scheduled",
    "running",
    "paused",
    "completed",
    "cancelled",
    "failed",
)
RECIPIENT_STATUSES = ("pending", "skipped", "queued", "sent", "delivered", "read", "failed")
VARIABLE_SOURCE_TYPES = ("contact_field", "attribute", "static")
# The header also takes an uploaded file (picture, video or document headers).
HEADER_SOURCE_TYPES = (*VARIABLE_SOURCE_TYPES, "media")
AUDIENCE_MATCHES = ("any", "all")
# Resend to failed contacts (resend.py): the fix an included failure needs first, and why a failed
# contact is left out.
RESEND_FIXES = (
    "payment",
    "template",
    "values",
    "account",
    "number",
    "connection",
    "file",
    "file_type",
    "plan",
)
RESEND_LEFT_OUT_REASONS = (
    "opted_out",
    "unconfirmed",
    "cannot_help",
    "not_opted_in",
    "invalid",
    "already_resent",
    "wait_24_hours",
    "over_limit",
    "no_longer_failed",
    "contact_deleted",
)

ENUM_NAME_OVERRIDES = {
    "CampaignStatusEnum": CAMPAIGN_STATUSES,
    "RecipientStatusEnum": RECIPIENT_STATUSES,
    "VariableSourceTypeEnum": VARIABLE_SOURCE_TYPES,
    "HeaderSourceTypeEnum": HEADER_SOURCE_TYPES,
    "AudienceMatchEnum": AUDIENCE_MATCHES,
    "ResendFixEnum": RESEND_FIXES,
    "ResendLeftOutReasonEnum": RESEND_LEFT_OUT_REASONS,
}
