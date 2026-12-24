"""Contract enum names for billing (docs/contracts/wave-2.md, billing-cashfree.md). Values only;
no model imports."""

SUBSCRIPTION_STATUSES = (
    "awaiting_payment",
    "trialing",
    "pending",
    "active",
    "halted",
    "cancelled",
    "expired",
)
BILLING_INTERVALS = ("monthly", "annual")
INVOICE_STATUSES = ("issued", "paid", "void")
CASHFREE_MODES = ("sandbox", "production")
# Same values as payments' PaymentProviderEnum, so the schema reuses that component.
BILLING_PROVIDERS = ("razorpay", "cashfree")
PAYMENT_MODES = ("autopay", "one_time")
TRIAL_UNAVAILABLE_REASONS = ("already_used", "not_on_sale", "not_needed")
# Why nothing can be sent (entitlements.SEND_BLOCK_REASONS).
SEND_BLOCK_REASONS = ("trial_required", "plan_ended")

ENUM_NAME_OVERRIDES = {
    "BillingPaymentModeEnum": PAYMENT_MODES,
    "SubscriptionStatusEnum": SUBSCRIPTION_STATUSES,
    "BillingIntervalEnum": BILLING_INTERVALS,
    "InvoiceStatusEnum": INVOICE_STATUSES,
    "CashfreeModeEnum": CASHFREE_MODES,
    "TrialUnavailableReasonEnum": TRIAL_UNAVAILABLE_REASONS,
    "SendBlockReasonEnum": SEND_BLOCK_REASONS,
}
