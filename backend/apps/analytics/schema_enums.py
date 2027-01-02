"""Contract enum names for analytics (docs/contracts/analytics.md). No model imports.

Both value sets overlap enums of other apps, so they carry their own labels: drf-spectacular keys
overrides on (value, label) pairs, and a second override with the same pairs as ``orders``'
``PaymentMethodEnum`` would be a duplicate.
"""

# Outbound message sources: inbox's MessageSourceEnum without ``inbound``.
MESSAGE_SOURCES = (
    ("inbox", "Inbox"),
    ("campaign", "Campaign"),
    ("automation", "Automation"),
    ("api", "API"),
    ("commerce", "Commerce"),
)
# Blank (no method chosen yet) is allowed on the field itself.
PAYMENT_METHODS = (
    ("online", "Online payment"),
    ("cod", "Cash on delivery (COD)"),
)
REPORTS = ("messages", "templates", "campaigns", "team", "commerce")

# Workspace alerts (alerts.py).
ALERT_LEVELS = ("urgent", "attention", "info")
ALERT_AREAS = (
    "whatsapp",
    "campaigns",
    "templates",
    "billing",
    "store",
    "catalog",
    "orders",
    "account",
)
ALERT_SUBJECT_TYPES = ("waba", "phone_number", "campaign", "template", "catalog")
# Every kind, in the order alerts of one level are listed (most important first).
ALERT_KINDS = (
    "plan_ended",
    "meta_payment",
    "access_lost",
    "account_restricted",
    "whatsapp_setup_failed",
    "number_not_registered",
    "display_name_not_approved",
    "campaign_paused",
    "email_not_verified",
    "trial_not_started",
    "autopay_failed",
    "number_limited",
    "template_category_limit",
    "template_disabled",
    "template_paused",
    "store_payment_invalid",
    "catalog_problem",
    "order_alert_unsent",
    "quality_low",
    "display_name_declined",
    "trial_ending",
    "plan_ending",
    "campaign_speed_limit",
    "campaign_failures",
    "template_rejected",
    "quality_medium",
    "whatsapp_not_connected",
)

ENUM_NAME_OVERRIDES = {
    "AnalyticsMessageSourceEnum": MESSAGE_SOURCES,
    "AnalyticsPaymentMethodEnum": PAYMENT_METHODS,
    "AlertLevelEnum": ALERT_LEVELS,
    "AlertAreaEnum": ALERT_AREAS,
    "AlertSubjectTypeEnum": ALERT_SUBJECT_TYPES,
    "AlertKindEnum": ALERT_KINDS,
}
