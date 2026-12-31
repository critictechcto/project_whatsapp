# The messaging limit estimate (docs/contracts/messaging-limits.md). Values only.
MESSAGING_LIMIT_STATES = ("known", "unlimited", "unknown")
MESSAGING_LIMIT_LEVELS = ("ok", "nearly_used", "used_up", "unlimited", "unknown")

ENUM_NAME_OVERRIDES = {
    "WabaStatusEnum": "apps.whatsapp.models.WhatsAppBusinessAccount.Status",
    "WabaOnboardingStatusEnum": "apps.whatsapp.models.WhatsAppBusinessAccount.OnboardingStatus",
    "PhoneQualityRatingEnum": "apps.whatsapp.models.PhoneNumber.QualityRating",
    "PhoneRegistrationStatusEnum": "apps.whatsapp.models.PhoneNumber.RegistrationStatus",
    "MessagingLimitStateEnum": MESSAGING_LIMIT_STATES,
    "MessagingLimitLevelEnum": MESSAGING_LIMIT_LEVELS,
}
