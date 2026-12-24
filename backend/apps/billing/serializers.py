"""Billing API shapes (docs/contracts/wave-2.md, billing-cashfree.md). Money is integer paise
(``*_paise``)."""

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from common.phone import InvalidPhoneNumber, normalize_e164

from . import autopay, entitlements, gst, services, trial
from .schema_enums import (
    BILLING_INTERVALS,
    BILLING_PROVIDERS,
    CASHFREE_MODES,
    INVOICE_STATUSES,
    PAYMENT_MODES,
    SEND_BLOCK_REASONS,
    SUBSCRIPTION_STATUSES,
    TRIAL_UNAVAILABLE_REASONS,
)

GSTIN_PATTERN = r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
STATE_CODE_PATTERN = r"^\d{2}$"
POSTAL_CODE_PATTERN = r"^\d{6}$"

# --- Plans and subscription -----------------------------------------------------------------


class PlanLimitsSerializer(serializers.Serializer):
    whatsapp_numbers = serializers.IntegerField(read_only=True, allow_null=True)
    members = serializers.IntegerField(read_only=True, allow_null=True)
    contacts = serializers.IntegerField(read_only=True, allow_null=True)


class FirstMonthOfferSerializer(serializers.Serializer):
    """The discounted first month of a monthly plan for a workspace that bought the trial."""

    discount_percent = serializers.IntegerField(read_only=True)
    list_price_paise = serializers.IntegerField(
        read_only=True, help_text="A month at the full price, before GST."
    )
    subtotal_paise = serializers.IntegerField(
        read_only=True, help_text="The first month after the discount, before GST."
    )
    first_charge_paise = serializers.IntegerField(
        read_only=True,
        help_text="Charged when auto-pay is approved (GST-inclusive when GST is on).",
    )
    first_period_end = serializers.DateTimeField(
        read_only=True, help_text="When the discounted month ends and the first full charge is."
    )
    recurring_charge_paise = serializers.IntegerField(
        read_only=True, help_text="Charged each month after that (the Razorpay plan amount)."
    )


class PlanSerializer(serializers.Serializer):
    id = serializers.CharField(
        source="slug", read_only=True, help_text="Plan slug, e.g. sell, engage or complete."
    )
    name = serializers.CharField(read_only=True)
    monthly_price_paise = serializers.SerializerMethodField(
        help_text=(
            "Per month, before GST, from the Razorpay plan; null when monthly can't be bought "
            "right now."
        )
    )
    annual_price_paise = serializers.SerializerMethodField(
        help_text=(
            "Per year, before GST, from the Razorpay plan; null when annual can't be bought "
            "right now."
        )
    )
    limits = PlanLimitsSerializer(read_only=True, help_text="null means unlimited.")
    features = serializers.ListField(child=serializers.CharField(), read_only=True)
    first_month_offer = serializers.SerializerMethodField(
        help_text=(
            "The calling workspace's discounted first month of this plan (monthly, auto-pay) "
            "after buying the trial; null otherwise and on public-plans."
        )
    )

    @extend_schema_field(FirstMonthOfferSerializer(allow_null=True))
    def get_first_month_offer(self, obj) -> dict | None:
        workspace = self.context.get("workspace")
        if workspace is None:
            return None
        quote = trial.offer_quote(
            workspace,
            obj,
            "monthly",
            now=self.context.get("now"),
            purchase=self.context.get("trial_purchase"),
            buyer_state_code=self.context.get("buyer_state_code"),
        )
        return trial.first_month_offer_data(quote)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_monthly_price_paise(self, obj) -> int | None:
        return obj.price_paise("monthly")

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_annual_price_paise(self, obj) -> int | None:
        return obj.price_paise("annual")


def _rate_field(kind: str) -> serializers.DecimalField:
    return serializers.DecimalField(
        max_digits=10,
        decimal_places=4,
        read_only=True,
        help_text=f"Meta's charge per {kind} message in INR, before GST.",
    )


class MetaRatesSerializer(serializers.Serializer):
    """Meta's current per-message rates for India (``WHATSAPP_RATE_CARD_INR``). Meta bills them
    to the business's own WhatsApp Business Account and may change them."""

    marketing = _rate_field("marketing")
    utility = _rate_field("utility")
    authentication = _rate_field("authentication")
    service = _rate_field("service")
    free_service_per_number = serializers.IntegerField(
        read_only=True,
        help_text="Service messages Meta leaves free per phone number per calendar month.",
    )
    as_of = serializers.DateField(
        read_only=True, help_text="When these rates were last checked against Meta's."
    )


class PublicTrialSerializer(serializers.Serializer):
    price_paise = serializers.IntegerField(read_only=True, help_text="Before GST.")
    amount_paise = serializers.IntegerField(
        read_only=True,
        help_text="Charged with GST at the seller's own state (display only; the checkout uses "
        "the buyer's state).",
    )
    days = serializers.IntegerField(read_only=True)
    first_month_discount_percent = serializers.IntegerField(read_only=True)
    offer_days_after_trial = serializers.IntegerField(read_only=True)


class PublicPlansSerializer(serializers.Serializer):
    gst_rate_percent = serializers.IntegerField(
        read_only=True, help_text="GST added to plan prices at checkout; 0 while not charged."
    )
    plans = PlanSerializer(many=True, read_only=True, help_text="Active plans in display order.")
    meta_rates = MetaRatesSerializer(
        read_only=True, help_text="Meta's message rates, for the landing page cost calculator."
    )
    trial = PublicTrialSerializer(
        read_only=True, allow_null=True, help_text="The paid trial; null when it isn't on sale."
    )


class TrialPriceSerializer(serializers.Serializer):
    price_paise = serializers.IntegerField(read_only=True, help_text="Before GST.")
    amount_paise = serializers.IntegerField(
        read_only=True, help_text="Charged (GST-inclusive when GST is on)."
    )
    days = serializers.IntegerField(read_only=True)


class TrialOfferWindowSerializer(serializers.Serializer):
    discount_percent = serializers.IntegerField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True, help_text="Last moment to use it.")
    first_period_end_if_bought_now = serializers.DateTimeField(read_only=True)


class TrialOfferSerializer(serializers.Serializer):
    can_buy_trial = serializers.BooleanField(read_only=True)
    trial_unavailable_reason = serializers.ChoiceField(
        choices=TRIAL_UNAVAILABLE_REASONS, read_only=True, allow_null=True
    )
    trial = TrialPriceSerializer(
        read_only=True, allow_null=True, help_text="What buying the trial now costs."
    )
    purchased = serializers.BooleanField(read_only=True)
    trial_ends_at = serializers.DateTimeField(read_only=True, allow_null=True)
    offer = TrialOfferWindowSerializer(
        read_only=True, allow_null=True, help_text="Present while the first-month offer is open."
    )
    offer_used = serializers.BooleanField(read_only=True)


class NextChargeSerializer(serializers.Serializer):
    at = serializers.DateTimeField(read_only=True)
    amount_paise = serializers.IntegerField(read_only=True, help_text="GST-inclusive.")


class OfferMonthSerializer(serializers.Serializer):
    discount_percent = serializers.IntegerField(read_only=True)
    paid_paise = serializers.IntegerField(
        read_only=True, help_text="Paid for the discounted month (GST-inclusive when GST is on)."
    )


class ScheduledPlanSerializer(serializers.Serializer):
    plan_id = serializers.CharField(read_only=True, help_text="Plan slug.")
    interval = serializers.ChoiceField(choices=BILLING_INTERVALS, read_only=True)
    starts_at = serializers.DateTimeField(
        read_only=True, help_text="The end of the current paid period; first charged then."
    )


class SubscriptionSerializer(serializers.Serializer):
    plan = PlanSerializer(read_only=True)
    status = serializers.ChoiceField(choices=SUBSCRIPTION_STATUSES, read_only=True)
    interval = serializers.ChoiceField(choices=BILLING_INTERVALS, read_only=True)
    trial_ends_at = serializers.DateTimeField(read_only=True, allow_null=True)
    current_period_start = serializers.DateTimeField(read_only=True, allow_null=True)
    current_period_end = serializers.DateTimeField(read_only=True, allow_null=True)
    cancel_at_period_end = serializers.BooleanField(read_only=True)
    provider = serializers.ChoiceField(
        choices=BILLING_PROVIDERS,
        source="provider_or_none",
        read_only=True,
        allow_null=True,
        help_text="Gateway of the paid plan; null on a trial.",
    )
    payment_mode = serializers.ChoiceField(
        choices=PAYMENT_MODES,
        read_only=True,
        allow_null=True,
        help_text=(
            "autopay (a Razorpay subscription that charges again by itself) or one_time (a "
            "prepaid period, renewed by paying again); null before a paid plan, e.g. on a trial."
        ),
    )
    auto_renews = serializers.BooleanField(
        read_only=True,
        help_text="True for an active auto-pay subscription; prepaid plans never renew.",
    )
    gst_rate_percent = serializers.SerializerMethodField(
        help_text="GST added to plan prices at checkout; 0 while UpChatz doesn't charge GST."
    )
    checkout_provider = serializers.SerializerMethodField(
        help_text="The gateway a new checkout uses."
    )
    can_send = serializers.SerializerMethodField(
        help_text="False while the workspace awaits payment or once its access has ended "
        "(halted, cancelled, expired): nothing can be sent."
    )
    send_block_reason = serializers.SerializerMethodField(
        help_text="Why nothing can be sent: trial_required (awaiting payment), plan_ended "
        "(access ended); null while sending is allowed."
    )
    trial_offer = serializers.SerializerMethodField()
    next_charge = serializers.SerializerMethodField(
        help_text="The next automatic charge of an auto-pay plan (or of an approved plan "
        "change, at its start); null when nothing will be charged."
    )
    offer_month = serializers.SerializerMethodField(
        help_text="While the current period is the discounted first month; null otherwise."
    )
    scheduled_plan = serializers.SerializerMethodField(
        help_text="An approved plan change that starts when the current paid period ends."
    )

    def get_gst_rate_percent(self, obj) -> int:
        return services.gst_rate_percent()

    def get_can_send(self, obj) -> bool:
        return entitlements.block_reason_for(obj.status) is None

    @extend_schema_field(
        serializers.ChoiceField(choices=SEND_BLOCK_REASONS, allow_null=True)
    )
    def get_send_block_reason(self, obj) -> str | None:
        return entitlements.block_reason_for(obj.status)

    @extend_schema_field(TrialOfferSerializer)
    def get_trial_offer(self, obj) -> dict:
        return TrialOfferSerializer(trial.trial_offer(obj)).data

    @extend_schema_field(NextChargeSerializer(allow_null=True))
    def get_next_charge(self, obj) -> dict | None:
        charge = autopay.next_charge(obj)
        return NextChargeSerializer(charge).data if charge else None

    @extend_schema_field(OfferMonthSerializer(allow_null=True))
    def get_offer_month(self, obj) -> dict | None:
        month = autopay.offer_month(obj)
        return OfferMonthSerializer(month).data if month else None

    @extend_schema_field(ScheduledPlanSerializer(allow_null=True))
    def get_scheduled_plan(self, obj) -> dict | None:
        change = autopay.scheduled_plan(obj)
        return ScheduledPlanSerializer(change).data if change else None

    @extend_schema_field(serializers.ChoiceField(choices=BILLING_PROVIDERS))
    def get_checkout_provider(self, obj) -> str:
        return settings.BILLING_PROVIDER


class CheckoutSerializer(serializers.Serializer):
    plan_id = serializers.CharField(
        max_length=32,
        help_text="An active plan: sell, engage or complete. Retired plans can't be bought.",
    )
    interval = serializers.ChoiceField(choices=BILLING_INTERVALS)
    payment_mode = serializers.ChoiceField(
        choices=PAYMENT_MODES,
        required=False,
        help_text=(
            "Optional. Razorpay plans are paid by auto-pay only (one_time is refused); Cashfree "
            "has no auto-pay and sells one prepaid period."
        ),
    )
    promo_code = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Promo codes are switched off: a non-blank code is 400 promo_codes_unavailable.",
    )


class PromoCodeCheckSerializer(serializers.Serializer):
    code = serializers.CharField(
        allow_blank=True, help_text="As typed; spaces around it and letter case don't matter."
    )


class PromoCodePlanQuoteSerializer(serializers.Serializer):
    plan_id = serializers.CharField(read_only=True, help_text="Plan slug.")
    list_price_paise = serializers.IntegerField(
        read_only=True, help_text="The full price of a month, before GST."
    )
    discount_paise = serializers.IntegerField(read_only=True, help_text="Taken off, before GST.")
    price_paise = serializers.IntegerField(
        read_only=True, help_text="The first month with the code, before GST."
    )
    amount_paise = serializers.IntegerField(
        read_only=True, help_text="What would be charged (GST-inclusive when GST is on)."
    )


class PromoCodeQuoteSerializer(serializers.Serializer):
    """What a promo code does to one month of each plan it works for. Later months cost the full
    price. Nothing is reserved; the checkout works the amounts out again."""

    code = serializers.CharField(read_only=True, help_text="The code as stored.")
    percent_off = serializers.IntegerField(read_only=True)
    interval = serializers.ChoiceField(
        choices=BILLING_INTERVALS, read_only=True, help_text="Always monthly."
    )
    payment_mode = serializers.ChoiceField(
        choices=PAYMENT_MODES, read_only=True, help_text="Always one_time."
    )
    plans = PromoCodePlanQuoteSerializer(
        many=True, read_only=True, help_text="The eligible plans that can be bought now."
    )


class CheckoutTermsSerializer(serializers.Serializer):
    """What an auto-pay checkout charges, for the terms shown before paying."""

    amount_today_paise = serializers.IntegerField(
        read_only=True,
        help_text="Charged when the mandate is approved: the discounted month, the plan amount, "
        "or 0 for a plan change that starts later.",
    )
    next_charge_at = serializers.DateTimeField(read_only=True)
    next_charge_paise = serializers.IntegerField(read_only=True)
    interval = serializers.ChoiceField(choices=BILLING_INTERVALS, read_only=True)
    discount_percent = serializers.IntegerField(read_only=True, allow_null=True)
    cancel_hint = serializers.CharField(read_only=True)
    note = serializers.CharField(
        read_only=True,
        allow_null=True,
        help_text="A plan change: Razorpay may place a small refundable check on approval.",
    )


class CheckoutPrefillSerializer(serializers.Serializer):
    name = serializers.CharField(read_only=True)
    email = serializers.EmailField(read_only=True)


class CheckoutSessionSerializer(serializers.Serializer):
    """Options for Razorpay Checkout (an auto-pay subscription or a one-time order) or Cashfree
    Checkout (a one-time order); fields another flow doesn't use are null."""

    provider = serializers.ChoiceField(choices=BILLING_PROVIDERS, read_only=True)
    payment_mode = serializers.ChoiceField(
        choices=PAYMENT_MODES,
        read_only=True,
        help_text="autopay (Razorpay subscription) or one_time (prepaid order).",
    )
    name = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    prefill = CheckoutPrefillSerializer(read_only=True)
    key_id = serializers.CharField(read_only=True, allow_null=True, help_text="Razorpay only.")
    subscription_id = serializers.CharField(
        read_only=True, allow_null=True, help_text="Razorpay auto-pay only."
    )
    order_id = serializers.CharField(
        read_only=True,
        allow_null=True,
        help_text="One-time payments: the Razorpay order_… id or the Cashfree order id.",
    )
    payment_session_id = serializers.CharField(
        read_only=True, allow_null=True, help_text="Cashfree only."
    )
    mode = serializers.ChoiceField(
        choices=CASHFREE_MODES, read_only=True, allow_null=True, help_text="Cashfree only."
    )
    amount_paise = serializers.IntegerField(
        read_only=True,
        allow_null=True,
        help_text="One-time payments: the amount charged (GST-inclusive when GST is on).",
    )
    terms = CheckoutTermsSerializer(
        read_only=True, allow_null=True, help_text="Razorpay auto-pay only."
    )


class CheckoutVerifySerializer(serializers.Serializer):
    """One of: ``order_id`` (Cashfree); ``razorpay_payment_id`` + ``razorpay_order_id`` +
    ``razorpay_signature`` (Razorpay one-time); ``razorpay_payment_id`` +
    ``razorpay_subscription_id`` + ``razorpay_signature`` (Razorpay auto-pay)."""

    FORMS = (
        ("order_id",),
        ("razorpay_payment_id", "razorpay_order_id", "razorpay_signature"),
        ("razorpay_payment_id", "razorpay_subscription_id", "razorpay_signature"),
    )

    order_id = serializers.CharField(max_length=64, required=False, help_text="Cashfree.")
    razorpay_payment_id = serializers.CharField(max_length=64, required=False)
    razorpay_order_id = serializers.CharField(
        max_length=64, required=False, help_text="Razorpay one-time payments."
    )
    razorpay_subscription_id = serializers.CharField(
        max_length=64, required=False, help_text="Razorpay auto-pay."
    )
    razorpay_signature = serializers.CharField(max_length=256, required=False)

    def validate(self, attrs: dict) -> dict:
        sent = {field for field, value in attrs.items() if value}
        if any(sent == set(form) for form in self.FORMS):
            return attrs
        raise serializers.ValidationError(
            "Send order_id; or razorpay_payment_id, razorpay_order_id and razorpay_signature; "
            "or razorpay_payment_id, razorpay_subscription_id and razorpay_signature."
        )


class CancelSubscriptionSerializer(serializers.Serializer):
    at_period_end = serializers.BooleanField(
        default=True, help_text="Keep access until the paid period ends."
    )


# --- Billing profile, invoices, usage -------------------------------------------------------


class BillingProfileSerializer(serializers.Serializer):
    legal_name = serializers.CharField(max_length=255)
    gstin = serializers.RegexField(
        GSTIN_PATTERN, allow_blank=True, help_text='15-character GSTIN, or "" if unregistered.'
    )
    email = serializers.EmailField()
    address_line1 = serializers.CharField(max_length=255)
    address_line2 = serializers.CharField(max_length=255, allow_blank=True, default="")
    city = serializers.CharField(max_length=120)
    state_code = serializers.RegexField(STATE_CODE_PATTERN, help_text="2-digit GST state code.")
    postal_code = serializers.RegexField(POSTAL_CODE_PATTERN, help_text="6-digit PIN code.")
    phone = serializers.CharField(
        max_length=20,
        allow_blank=True,
        required=False,
        help_text="E.164 (a 10-digit Indian number is accepted). Needed for Cashfree checkout.",
    )

    def validate_phone(self, value: str) -> str:
        if not value.strip():
            return ""
        try:
            return normalize_e164(value, "IN")
        except InvalidPhoneNumber:
            raise serializers.ValidationError(
                "Enter a 10-digit Indian mobile number or an international number with +."
            ) from None

    def to_internal_value(self, data):
        if hasattr(data, "get") and isinstance(data.get("gstin"), str):
            data = {**data, "gstin": data["gstin"].strip().upper()}
        return super().to_internal_value(data)

    def validate_gstin(self, value: str) -> str:
        errors = gst.gstin_errors(value) if value else []
        if errors:
            raise serializers.ValidationError(errors)
        return value

    def validate_state_code(self, value: str) -> str:
        if value not in gst.GST_STATE_CODES:
            raise serializers.ValidationError("Enter a valid 2-digit GST state code.")
        return value

    def validate(self, attrs: dict) -> dict:
        # On PATCH, check the GSTIN against the stored state code (and vice versa).
        gstin = attrs.get("gstin", getattr(self.instance, "gstin", ""))
        state_code = attrs.get("state_code", getattr(self.instance, "state_code", ""))
        if gstin and state_code and gstin[:2] != state_code:
            field = "state_code" if "state_code" in attrs else "gstin"
            raise serializers.ValidationError(
                {field: ["The state code must match the first two digits of the GSTIN."]}
            )
        return attrs

    def update(self, instance, validated_data: dict):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class InvoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    number = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=INVOICE_STATUSES, read_only=True)
    issued_at = serializers.DateTimeField(read_only=True)
    period_start = serializers.DateTimeField(read_only=True)
    period_end = serializers.DateTimeField(read_only=True)
    list_price_paise = serializers.IntegerField(
        read_only=True,
        allow_null=True,
        help_text="The full price before GST when a promo code was used, else null.",
    )
    discount_paise = serializers.IntegerField(
        read_only=True, help_text="Taken off before GST by the promo code; 0 without one."
    )
    promo_code = serializers.CharField(read_only=True, help_text='"" without a promo code.')
    subtotal_paise = serializers.IntegerField(read_only=True)
    cgst_paise = serializers.IntegerField(read_only=True)
    sgst_paise = serializers.IntegerField(read_only=True)
    igst_paise = serializers.IntegerField(read_only=True)
    total_paise = serializers.IntegerField(read_only=True)
    download_url = serializers.CharField(
        read_only=True, help_text="API path of the PDF; send the usual auth and workspace headers."
    )


class UsageMetricSerializer(serializers.Serializer):
    key = serializers.CharField(read_only=True, help_text="whatsapp_numbers, members or contacts.")
    used = serializers.IntegerField(read_only=True)
    limit = serializers.IntegerField(read_only=True, allow_null=True, help_text="null = unlimited.")


class UsageSerializer(serializers.Serializer):
    metrics = UsageMetricSerializer(many=True, read_only=True)
