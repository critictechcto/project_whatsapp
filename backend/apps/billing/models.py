"""Billing models. Money is integer paise. Plan prices come from Razorpay plans
(:mod:`apps.billing.prices`); UpChatz stores no price of its own."""

import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q

from common.models import TenantScopedModel, UUIDTimeStampedModel

from .gst import GST_STATE_CODES, validate_gstin, validate_state_code

PROFILE_REQUIRED_FIELDS = (
    "legal_name",
    "email",
    "address_line1",
    "city",
    "state_code",
    "postal_code",
)
PROFILE_FIELDS = (
    "legal_name",
    "gstin",
    "email",
    "address_line1",
    "address_line2",
    "city",
    "state_code",
    "postal_code",
)


class BillingProvider(models.TextChoices):
    """The gateway that took a payment (``settings.BILLING_PROVIDERS``)."""

    RAZORPAY = "razorpay", "Razorpay"
    CASHFREE = "cashfree", "Cashfree"


class PaymentMode(models.TextChoices):
    """How a paid plan is paid: a Razorpay auto-pay subscription or one prepaid period."""

    AUTOPAY = "autopay", "Auto-pay"
    ONE_TIME = "one_time", "Pay once"


class Plan(models.Model):
    """A subscription plan. ``limits`` maps metric keys to a cap; ``null`` means unlimited.

    The price of each interval is the amount of its Razorpay plan (:mod:`apps.billing.prices`)."""

    slug = models.SlugField(primary_key=True, max_length=32)
    name = models.CharField(max_length=64)
    razorpay_plan_id_monthly = models.CharField(
        max_length=64,
        blank=True,
        help_text="Razorpay plan (plan_...) billed monthly. Blank: RAZORPAY_PLAN_IDS, if set.",
    )
    razorpay_plan_id_annual = models.CharField(
        max_length=64,
        blank=True,
        help_text="Razorpay plan (plan_...) billed yearly. Blank: RAZORPAY_PLAN_IDS, if set.",
    )
    limits = models.JSONField(default=dict, blank=True)
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "slug")

    def __str__(self) -> str:
        return self.name

    def configured_razorpay_plan_id(self, interval: str) -> str:
        """The plan's own field for ``interval`` (no settings fallback)."""
        if interval == "annual":
            return self.razorpay_plan_id_annual
        return self.razorpay_plan_id_monthly

    def settings_razorpay_plan_id(self, interval: str) -> str:
        """``RAZORPAY_PLAN_IDS[slug][interval]``, or ``""``."""
        value = ((settings.RAZORPAY_PLAN_IDS or {}).get(self.slug) or {}).get(interval)
        return value if isinstance(value, str) else ""

    def razorpay_plan_id(self, interval: str) -> str:
        """The Razorpay plan id for ``interval``: the field, else ``RAZORPAY_PLAN_IDS``, else
        ``""``."""
        return self.configured_razorpay_plan_id(interval) or self.settings_razorpay_plan_id(
            interval
        )

    def price_paise(self, interval: str) -> int | None:
        """The price before GST, from the Razorpay plan; None when this interval can't be
        bought right now. Never raises."""
        from .prices import price_paise

        return price_paise(self, interval)

    def limit(self, metric: str) -> int | None:
        value = (self.limits or {}).get(metric)
        return None if value is None else int(value)


class RazorpayPlan(models.Model):
    """A read-only copy of a Razorpay plan. Razorpay plans can't change once created, so the copy
    never goes stale. ``plan``/``interval`` record which UpChatz plan it was fetched for, so
    webhooks still map subscriptions on an older Razorpay plan."""

    id = models.CharField(primary_key=True, max_length=64, help_text="Razorpay plan_... id.")
    plan = models.ForeignKey(
        Plan, on_delete=models.SET_NULL, null=True, blank=True, related_name="razorpay_plans"
    )
    interval = models.CharField(
        max_length=16, choices=(("monthly", "Monthly"), ("annual", "Annual"))
    )
    period = models.CharField(max_length=16, help_text="Razorpay's period: monthly, yearly, ...")
    period_interval = models.PositiveSmallIntegerField(help_text="Periods per billing cycle.")
    amount_paise = models.PositiveIntegerField(
        help_text="Charged by Razorpay per cycle; GST-inclusive when GST is on."
    )
    currency = models.CharField(max_length=3)
    item_name = models.CharField(max_length=255, blank=True)
    fetched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("plan_id", "interval", "-fetched_at")

    def __str__(self) -> str:
        return f"{self.id} ({self.item_name or self.interval})"


class Subscription(UUIDTimeStampedModel):
    """A workspace's plan and billing state. Every workspace has one (``services``)."""

    class Status(models.TextChoices):
        # A new workspace before its trial (or a plan) is paid: nothing can be sent.
        AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
        TRIALING = "trialing", "Trialing"
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        HALTED = "halted", "Halted"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    class Interval(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        ANNUAL = "annual", "Annual"

    workspace = models.OneToOneField(
        "tenants.Workspace", on_delete=models.CASCADE, related_name="billing_subscription"
    )
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.TRIALING)
    interval = models.CharField(max_length=16, choices=Interval.choices, default=Interval.MONTHLY)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    # When the current Razorpay subscription first became active; null while checkout is open.
    activated_at = models.DateTimeField(null=True, blank=True)
    razorpay_subscription_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    razorpay_customer_id = models.CharField(max_length=64, blank=True)
    # Plan and interval chosen at checkout; applied when Razorpay activates the subscription.
    checkout_plan = models.ForeignKey(
        Plan, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    checkout_interval = models.CharField(max_length=16, choices=Interval.choices, blank=True)
    # Gateway of the current paid plan; blank until one starts.
    provider = models.CharField(max_length=16, choices=BillingProvider.choices, blank=True)
    # The paid plan is prepaid (one period paid once through a ``BillingOrder``, never charged
    # again by itself) rather than a Razorpay auto-pay subscription. Cashfree plans always are.
    prepaid = models.BooleanField(default=False)
    # "<period end iso>:<days>" of the last renewal reminder, so each is sent once per period.
    renewal_reminder_key = models.CharField(max_length=64, blank=True)
    # While a charge is retried (Razorpay ``pending``) or a plan change's first charge is
    # awaited: access lasts until this moment, then the hourly task halts the plan. Set once per
    # retry; a new checkout never moves it. Cleared by a captured charge.
    payment_grace_ends_at = models.DateTimeField(null=True, blank=True)
    # When the last captured charge was taken: a failure event created at or before it is stale.
    last_charged_at = models.DateTimeField(null=True, blank=True)
    # Access ended by hand in admin: later charges are refunded, never restore the plan.
    ended_by_admin_at = models.DateTimeField(null=True, blank=True)
    # When Razorpay confirmed this row's subscription is cancelled after an admin end.
    razorpay_cancelled_at = models.DateTimeField(null=True, blank=True)
    # When access last ended (``transitions.end_access``: halted, cancelled or expired). Kept
    # when a plan starts again: messages queued before it are never sent, and only buyer updates
    # for orders placed before it go out while access is ended (billing-paid-trial.md, "When
    # access ends").
    access_ended_at = models.DateTimeField(null=True, blank=True)

    class Meta(UUIDTimeStampedModel.Meta):
        indexes = [
            models.Index(fields=["status", "trial_ends_at"], name="billing_sub_status_trial_idx")
        ]

    def __str__(self) -> str:
        return f"{self.plan_id} ({self.status}) for workspace {self.workspace_id}"

    @property
    def checkout_in_progress(self) -> bool:
        """A Razorpay subscription was created at checkout but hasn't been activated yet."""
        return bool(self.razorpay_subscription_id) and self.activated_at is None

    @property
    def is_razorpay(self) -> bool:
        """Paid through Razorpay (rows from before ``provider`` included). A Razorpay plan may
        be prepaid too: :attr:`is_autopay` means "a Razorpay subscription"."""
        if self.provider:
            return self.provider == BillingProvider.RAZORPAY
        return bool(self.razorpay_subscription_id)

    @property
    def is_cashfree(self) -> bool:
        return self.provider == BillingProvider.CASHFREE

    @property
    def is_prepaid(self) -> bool:
        """One prepaid period (a fulfilled ``BillingOrder``) that never renews by itself."""
        return self.prepaid or self.is_cashfree

    @property
    def is_autopay(self) -> bool:
        """Paid through a Razorpay subscription that charges again by itself."""
        return self.is_razorpay and not self.is_prepaid

    @property
    def payment_mode(self) -> str | None:
        """``one_time`` or ``autopay`` for the current (or last) paid plan; None before one."""
        if not self.provider:
            return None
        return PaymentMode.ONE_TIME if self.is_prepaid else PaymentMode.AUTOPAY

    @property
    def provider_or_none(self) -> str | None:
        return self.provider or None

    @property
    def auto_renews(self) -> bool:
        """A Razorpay subscription charges again by itself; prepaid plans never renew."""
        active = self.status == self.Status.ACTIVE
        return active and self.is_autopay and not self.cancel_at_period_end


class BillingProfile(UUIDTimeStampedModel):
    """Buyer details printed on GST invoices."""

    workspace = models.OneToOneField(
        "tenants.Workspace", on_delete=models.CASCADE, related_name="billing_profile"
    )
    legal_name = models.CharField(max_length=255, blank=True)
    gstin = models.CharField(max_length=15, blank=True, validators=[validate_gstin])
    email = models.EmailField(blank=True)
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=120, blank=True)
    state_code = models.CharField(max_length=2, blank=True, validators=[validate_state_code])
    postal_code = models.CharField(max_length=6, blank=True)
    # E.164. Optional, but a Cashfree checkout needs it.
    phone = models.CharField(max_length=16, blank=True)

    def __str__(self) -> str:
        return self.legal_name or f"Billing profile for workspace {self.workspace_id}"

    def clean(self) -> None:
        if self.gstin and self.state_code and self.gstin[:2] != self.state_code:
            raise ValidationError({"state_code": "Must match the first two digits of the GSTIN."})

    @property
    def is_complete(self) -> bool:
        return all(getattr(self, field) for field in PROFILE_REQUIRED_FIELDS)

    def snapshot(self) -> dict:
        data = {field: getattr(self, field) for field in PROFILE_FIELDS}
        data["state_name"] = GST_STATE_CODES.get(self.state_code, "")
        return data


class InvoiceSequence(models.Model):
    """Last serial issued per financial year; rows are locked while a number is allocated."""

    financial_year = models.CharField(max_length=7, primary_key=True)  # e.g. 2026-27
    last_serial = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.financial_year}: {self.last_serial}"


class Invoice(TenantScopedModel):
    """A GST tax invoice. Amounts and party details are snapshotted when it is issued."""

    class Status(models.TextChoices):
        ISSUED = "issued", "Issued"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    subscription = models.ForeignKey(
        Subscription, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices"
    )
    number = models.CharField(max_length=16, unique=True)
    financial_year = models.CharField(max_length=7)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ISSUED)
    issued_at = models.DateTimeField()
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    description = models.CharField(max_length=255, blank=True)
    plan_slug = models.CharField(max_length=32, blank=True)
    interval = models.CharField(max_length=16, blank=True)
    sac_code = models.CharField(max_length=8)
    currency = models.CharField(max_length=3, default="INR")
    gst_rate_percent = models.PositiveSmallIntegerField()
    subtotal_paise = models.PositiveIntegerField()
    cgst_paise = models.PositiveIntegerField(default=0)
    sgst_paise = models.PositiveIntegerField(default=0)
    igst_paise = models.PositiveIntegerField(default=0)
    total_paise = models.PositiveIntegerField()
    # The gateway's payment id: Razorpay ``pay_...`` or Cashfree ``cf_payment_id``.
    payment_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    payment_provider = models.CharField(max_length=16, choices=BillingProvider.choices, blank=True)
    razorpay_invoice_id = models.CharField(max_length=64, blank=True)
    seller = models.JSONField(default=dict)
    buyer = models.JSONField(default=dict)
    # Set only when a promo code lowered the price. Both amounts are before GST.
    list_price_paise = models.PositiveBigIntegerField(null=True, blank=True)
    discount_paise = models.PositiveBigIntegerField(default=0, db_default=0)
    promo_code = models.CharField(max_length=32, blank=True, default="", db_default="")

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_paise=0, list_price_paise__isnull=True)
                | Q(
                    list_price_paise__isnull=False,
                    subtotal_paise=F("list_price_paise") - F("discount_paise"),
                ),
                name="billing_invoice_discount_adds_up",
            ),
            models.CheckConstraint(
                condition=Q(
                    total_paise=F("subtotal_paise")
                    + F("cgst_paise")
                    + F("sgst_paise")
                    + F("igst_paise")
                ),
                name="billing_invoice_total_is_sum",
            ),
            models.CheckConstraint(
                condition=Q(igst_paise=0) | Q(cgst_paise=0, sgst_paise=0),
                name="billing_invoice_igst_or_cgst_sgst",
            ),
        ]

    def __str__(self) -> str:
        return self.number

    @property
    def download_url(self) -> str:
        """API path of the PDF (``apps.billing.invoice_pdf``); fetch it with the Bearer token."""
        return f"/api/v1/billing/invoices/{self.pk}/pdf/"


class BillingOrder(TenantScopedModel):
    """A prepaid plan purchase or a paid trial: one Razorpay or Cashfree order, fulfilled once
    (``services.fulfil_order``)."""

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"

    class Kind(models.TextChoices):
        PLAN = "plan", "Plan"
        TRIAL = "trial", "Trial"

    kind = models.CharField(
        max_length=8, choices=Kind.choices, default=Kind.PLAN, db_default=Kind.PLAN
    )
    provider = models.CharField(max_length=16, choices=BillingProvider.choices)
    # Razorpay's ``order_...`` id, or UpChatz's own Cashfree order id (``upc_...``).
    order_id = models.CharField(max_length=64, unique=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="billing_orders")
    interval = models.CharField(max_length=16, choices=Subscription.Interval.choices)
    amount_paise = models.PositiveIntegerField(help_text="GST-inclusive, as charged.")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATED)
    # Cashfree only, cleared once paid: it only opens Cashfree Checkout.
    payment_session_id = models.CharField(max_length=512, blank=True)
    # The gateway's payment id: Razorpay ``pay_...`` or Cashfree ``cf_payment_id``.
    payment_id = models.CharField(max_length=64, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    # A promo code's discount as worked out at checkout (before GST). Never recalculated.
    promo_code = models.ForeignKey(
        "PromoCode", on_delete=models.PROTECT, null=True, blank=True, related_name="orders"
    )
    discount_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    list_price_paise = models.PositiveBigIntegerField(null=True, blank=True)
    discount_paise = models.PositiveBigIntegerField(default=0, db_default=0)
    # A trial order's snapshot of the trial settings at checkout (null on plan orders).
    trial_price_paise = models.PositiveIntegerField(null=True, blank=True)
    trial_days = models.PositiveSmallIntegerField(null=True, blank=True)
    trial_discount_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    trial_offer_days_after_trial = models.PositiveSmallIntegerField(null=True, blank=True)
    # Razorpay ``rfnd_...`` of a full refund (a second trial payment); blank otherwise.
    refund_id = models.CharField(max_length=64, blank=True, default="", db_default="")

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    kind="plan",
                    trial_price_paise__isnull=True,
                    trial_days__isnull=True,
                    trial_discount_percent__isnull=True,
                    trial_offer_days_after_trial__isnull=True,
                )
                | Q(
                    kind="trial",
                    trial_price_paise__isnull=False,
                    trial_days__isnull=False,
                    trial_discount_percent__isnull=False,
                    trial_offer_days_after_trial__isnull=False,
                    promo_code__isnull=True,
                ),
                name="billing_order_trial_snapshot_complete",
            ),
            models.CheckConstraint(
                condition=Q(
                    promo_code__isnull=True,
                    discount_percent__isnull=True,
                    list_price_paise__isnull=True,
                    discount_paise=0,
                )
                | Q(
                    promo_code__isnull=False,
                    discount_percent__isnull=False,
                    list_price_paise__isnull=False,
                    list_price_paise__gt=F("discount_paise"),
                ),
                name="billing_order_discount_is_complete",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_id} ({self.status})"

    @property
    def subtotal_paise(self) -> int | None:
        """The discounted price before GST; None without a promo code."""
        if self.list_price_paise is None:
            return None
        return self.list_price_paise - self.discount_paise


PROMO_CODE_PATTERN = r"^[A-Z0-9_-]{3,32}$"
PROMO_CODE_MESSAGE = "Use 3 to 32 letters, numbers, - or _, without spaces."
PROMO_PERCENT_MIN, PROMO_PERCENT_MAX = 1, 90
PROMO_PERCENT_MESSAGE = (
    f"Enter a whole number from {PROMO_PERCENT_MIN} to {PROMO_PERCENT_MAX}, without a percent sign."
)


def normalise_promo_code(value: str) -> str:
    """The one spelling of a code: NFKC, trimmed, upper case."""
    return unicodedata.normalize("NFKC", value).strip().upper()


class PromoCode(UUIDTimeStampedModel):
    """A percentage off one monthly period bought with "pay once" on Razorpay
    (docs/contracts/billing-promo-codes.md). The rules live in :mod:`apps.billing.promo_codes`."""

    code = models.CharField(
        max_length=32,
        unique=True,
        validators=[RegexValidator(PROMO_CODE_PATTERN, PROMO_CODE_MESSAGE)],
        error_messages={
            "unique": "You already have this promo code. Capital and small letters count as "
            "the same."
        },
        help_text="What customers type: 3 to 32 letters, numbers, - or _, without spaces. "
        "Capital and small letters count as the same.",
    )
    percent_off = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(PROMO_PERCENT_MIN, PROMO_PERCENT_MESSAGE),
            MaxValueValidator(PROMO_PERCENT_MAX, PROMO_PERCENT_MESSAGE),
        ],
        help_text=f"How much to take off the first month. {PROMO_PERCENT_MESSAGE}",
    )
    plans = models.ManyToManyField(
        Plan,
        blank=True,
        related_name="promo_codes",
        help_text="Tick the plans this code works for. Tick none to allow every plan on sale.",
    )
    valid_from = models.DateTimeField(
        "starts",
        null=True,
        blank=True,
        help_text="India time. Leave empty to start right away.",
    )
    valid_until = models.DateTimeField(
        "ends",
        null=True,
        blank=True,
        help_text="India time. The code stops working at this moment. Leave empty for no end date.",
    )
    max_uses = models.PositiveIntegerField(
        "limit on uses",
        null=True,
        blank=True,
        validators=[MinValueValidator(1, "Enter 1 or more, or leave it empty for no limit.")],
        help_text="How many businesses can use this code in total. Each business can use a "
        "promo code only once. Leave empty for no limit.",
    )
    is_active = models.BooleanField(
        "on",
        default=True,
        help_text="Untick to stop the code. Customers who already paid with it keep their plan.",
    )
    note = models.TextField(
        "private note", blank=True, help_text="Only you see this note. Customers never do."
    )

    class Meta(UUIDTimeStampedModel.Meta):
        verbose_name = "promo code"
        verbose_name_plural = "promo codes"
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=PROMO_CODE_PATTERN), name="billing_promo_code_format"
            ),
            models.CheckConstraint(
                condition=Q(percent_off__gte=PROMO_PERCENT_MIN, percent_off__lte=PROMO_PERCENT_MAX),
                name="billing_promo_code_percent_range",
            ),
            models.CheckConstraint(
                condition=Q(max_uses__isnull=True) | Q(max_uses__gte=1),
                name="billing_promo_code_max_uses_positive",
            ),
            models.CheckConstraint(
                condition=Q(valid_from__isnull=True)
                | Q(valid_until__isnull=True)
                | Q(valid_until__gt=F("valid_from")),
                name="billing_promo_code_ends_after_start",
            ),
        ]

    def __str__(self) -> str:
        return self.code

    def save(self, *args, **kwargs) -> None:
        self.code = normalise_promo_code(self.code)
        super().save(*args, **kwargs)


class PromoRedemption(UUIDTimeStampedModel):
    """A confirmed discounted payment that counted as a use of its code. Amounts are copied from
    the order; ``workspace`` and ``billing_order`` go null when deleted, so the use still counts."""

    promo_code = models.ForeignKey(PromoCode, on_delete=models.PROTECT, related_name="redemptions")
    workspace = models.OneToOneField(
        "tenants.Workspace",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="billing_promo_redemption",
    )
    billing_order = models.OneToOneField(
        BillingOrder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="promo_redemption",
    )
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+")
    list_price_paise = models.PositiveBigIntegerField()
    discount_paise = models.PositiveBigIntegerField()
    amount_paise = models.PositiveBigIntegerField()
    redeemed_at = models.DateTimeField("date", db_index=True)

    class Meta(UUIDTimeStampedModel.Meta):
        ordering = ("-redeemed_at",)
        verbose_name = "promo code use"
        verbose_name_plural = "promo code uses"

    def __str__(self) -> str:
        return f"Use on {self.redeemed_at:%d %b %Y}"


class PromoHold(UUIDTimeStampedModel):
    """A use reserved while a workspace pays. At most one per workspace; ignored once expired."""

    workspace = models.OneToOneField(
        "tenants.Workspace", on_delete=models.CASCADE, related_name="billing_promo_hold"
    )
    promo_code = models.ForeignKey(PromoCode, on_delete=models.CASCADE, related_name="holds")
    expires_at = models.DateTimeField()

    class Meta(UUIDTimeStampedModel.Meta):
        indexes = [
            models.Index(fields=["promo_code", "expires_at"], name="billing_hold_code_expires_idx")
        ]

    def __str__(self) -> str:
        return f"Hold on {self.promo_code_id} for workspace {self.workspace_id}"


TRIAL_PRICE_MIN, TRIAL_PRICE_MAX = 100, 99_900
TRIAL_DAYS_MIN, TRIAL_DAYS_MAX = 1, 30
OFFER_PERCENT_MIN, OFFER_PERCENT_MAX = 1, 90
OFFER_DAYS_MIN, OFFER_DAYS_MAX = 0, 30


def _between(low: int, high: int, message: str) -> list:
    return [MinValueValidator(low, message), MaxValueValidator(high, message)]


class TrialSettings(models.Model):
    """The paid trial and the first-month offer (docs/contracts/billing-paid-trial.md). One row
    (pk 1, :func:`apps.billing.trial.trial_settings`). Every purchase copies these values, so
    an edit never changes what an earlier customer bought."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    trial_price_paise = models.PositiveIntegerField(
        "trial price in paise",
        default=9900,
        validators=_between(
            TRIAL_PRICE_MIN, TRIAL_PRICE_MAX, "Enter 100 to 99900 paise (₹1 to ₹999)."
        ),
        help_text="What the trial costs before GST, in paise: 9900 is ₹99. Allowed: ₹1 to ₹999.",
    )
    trial_days = models.PositiveSmallIntegerField(
        "trial length in days",
        default=14,
        validators=_between(TRIAL_DAYS_MIN, TRIAL_DAYS_MAX, "Enter 1 to 30 days."),
        help_text="How many days the trial lasts, counted from the payment. 1 to 30.",
    )
    first_month_discount_percent = models.PositiveSmallIntegerField(
        "first-month discount (%)",
        default=50,
        validators=_between(
            OFFER_PERCENT_MIN, OFFER_PERCENT_MAX, "Enter a whole number from 1 to 90."
        ),
        help_text="How much is taken off the first month of a monthly plan for businesses that "
        "bought the trial. A whole number from 1 to 90, without a percent sign.",
    )
    offer_days_after_trial = models.PositiveSmallIntegerField(
        "offer stays open (days after the trial)",
        default=7,
        validators=_between(OFFER_DAYS_MIN, OFFER_DAYS_MAX, "Enter 0 to 30 days."),
        help_text="How long after the trial ends the first-month discount can still be used. "
        "0 to 30.",
    )
    trial_on_sale = models.BooleanField(
        "trial on sale",
        default=True,
        help_text="Untick to stop selling the trial. Businesses that already bought it keep it. "
        "A checkout opened before you untick it can still be paid; that buyer gets the trial.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "trial settings"
        verbose_name_plural = "trial settings"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="billing_trial_settings_singleton"),
            models.CheckConstraint(
                condition=Q(
                    trial_price_paise__gte=TRIAL_PRICE_MIN, trial_price_paise__lte=TRIAL_PRICE_MAX
                ),
                name="billing_trial_price_range",
            ),
            models.CheckConstraint(
                condition=Q(trial_days__gte=TRIAL_DAYS_MIN, trial_days__lte=TRIAL_DAYS_MAX),
                name="billing_trial_days_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    first_month_discount_percent__gte=OFFER_PERCENT_MIN,
                    first_month_discount_percent__lte=OFFER_PERCENT_MAX,
                ),
                name="billing_trial_discount_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    offer_days_after_trial__gte=OFFER_DAYS_MIN,
                    offer_days_after_trial__lte=OFFER_DAYS_MAX,
                ),
                name="billing_trial_offer_days_range",
            ),
        ]

    def __str__(self) -> str:
        return "Trial settings"


class TrialPurchase(UUIDTimeStampedModel):
    """A paid trial: one per workspace, with a copy of what was promised. Kept when the
    workspace is deleted, for the once-per-business check."""

    workspace = models.OneToOneField(
        "tenants.Workspace",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="billing_trial_purchase",
    )
    workspace_id_copy = models.UUIDField(db_index=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    owner_email = models.CharField(max_length=254, blank=True, db_index=True)
    # SET_NULL, not PROTECT: a workspace's orders go when it is deleted, and the purchase must
    # stay for the once-per-business check.
    billing_order = models.OneToOneField(
        BillingOrder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="trial_purchase",
    )
    price_paise = models.PositiveIntegerField(help_text="Before GST.")
    amount_paise = models.PositiveIntegerField(help_text="Charged, GST-inclusive when GST is on.")
    trial_days = models.PositiveSmallIntegerField()
    discount_percent = models.PositiveSmallIntegerField()
    offer_days_after_trial = models.PositiveSmallIntegerField()
    trial_started_at = models.DateTimeField()
    trial_ends_at = models.DateTimeField()
    offer_ends_at = models.DateTimeField()
    offer_used_at = models.DateTimeField(null=True, blank=True)
    offer_checkout = models.ForeignKey(
        "AutopayCheckout", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    whatsapp_numbers = models.JSONField(default=list, blank=True)
    # Emails sent once each (``trial.send_trial_emails``).
    started_email_sent_at = models.DateTimeField(null=True, blank=True)
    trial_ending_key = models.CharField(max_length=16, blank=True)
    offer_ending_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta(UUIDTimeStampedModel.Meta):
        verbose_name = "trial purchase"
        verbose_name_plural = "trial purchases"
        indexes = [
            models.Index(fields=["trial_ends_at"], name="billing_trial_ends_idx"),
            models.Index(fields=["offer_ends_at"], name="billing_trial_offer_ends_idx"),
        ]

    def __str__(self) -> str:
        return f"Trial bought {self.trial_started_at:%d %b %Y}"


class AutopayCheckout(TenantScopedModel):
    """One Razorpay subscription created by a plan checkout, with what the customer saw."""

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        AUTHENTICATED = "authenticated", "Approved"
        ABANDONED = "abandoned", "Abandoned"
        REFUNDED = "refunded", "Refunded"

    class Mechanism(models.TextChoices):
        NONE = "none", "Full price"
        ADDON = "addon", "Add-on and later start"
        OFFER_ID = "offer_id", "Razorpay offer"

    razorpay_subscription_id = models.CharField(max_length=64, unique=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+")
    interval = models.CharField(max_length=16, choices=Subscription.Interval.choices)
    list_price_paise = models.PositiveBigIntegerField(help_text="Before GST.")
    discount_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    first_charge_paise = models.PositiveBigIntegerField(
        default=0, help_text="Charged at approval, GST-inclusive; 0 when Razorpay charges the plan."
    )
    recurring_charge_paise = models.PositiveBigIntegerField(
        help_text="The Razorpay plan amount, GST-inclusive."
    )
    first_period_end = models.DateTimeField(
        null=True, blank=True, help_text="Offer: when the first full charge happens."
    )
    # A plan change: the subscription starts (and is first charged) at this moment, the end of
    # the current paid period. Null for a checkout that starts now.
    starts_at = models.DateTimeField(null=True, blank=True)
    replaces_razorpay_subscription_id = models.CharField(max_length=64, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    mechanism = models.CharField(max_length=16, choices=Mechanism.choices, default=Mechanism.NONE)
    razorpay_offer_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATED)
    first_payment_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    authenticated_at = models.DateTimeField(null=True, blank=True)
    trial_purchase = models.ForeignKey(
        TrialPurchase, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    refund_id = models.CharField(max_length=64, blank=True)
    # Why a captured payment wasn't accepted (e.g. an amount mismatch), for the owner to check.
    problem = models.CharField(max_length=255, blank=True)
    # When Razorpay confirmed this subscription is cancelled (or ended): a checkout we gave up on
    # is cancelled there until this is set (``autopay.cancel_at_razorpay``, retried by reconcile).
    razorpay_cancelled_at = models.DateTimeField(null=True, blank=True)
    # When ``replaces_razorpay_subscription_id`` was confirmed cancelled at Razorpay.
    replaced_cancelled_at = models.DateTimeField(null=True, blank=True)
    first_charge_email_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        verbose_name = "auto-pay checkout"
        verbose_name_plural = "auto-pay checkouts"
        indexes = [
            models.Index(fields=["status", "created_at"], name="billing_autopay_status_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.razorpay_subscription_id} ({self.status})"

    @property
    def is_offer(self) -> bool:
        return self.discount_percent is not None

    @property
    def is_scheduled(self) -> bool:
        """A plan change that starts at the end of the current paid period."""
        return self.starts_at is not None

    @property
    def discount_paise(self) -> int:
        from .promo_codes import discount_for

        return discount_for(self.list_price_paise, self.discount_percent or 0)


class StrayPayment(UUIDTimeStampedModel):
    """A captured payment on a Razorpay subscription we no longer honour (an abandoned,
    refunded or replaced checkout): refunded in full, retried by the reconcile task until
    Razorpay confirms."""

    payment_id = models.CharField(max_length=64, unique=True)
    razorpay_subscription_id = models.CharField(max_length=64, blank=True)
    workspace = models.ForeignKey(
        "tenants.Workspace", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reason = models.CharField(max_length=64)
    refund_id = models.CharField(max_length=64, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)

    class Meta(UUIDTimeStampedModel.Meta):
        verbose_name = "stray payment"
        verbose_name_plural = "stray payments"

    def __str__(self) -> str:
        return f"{self.payment_id} ({'refunded' if self.refund_id else 'refund due'})"


class RazorpayEvent(UUIDTimeStampedModel):
    """A processed Razorpay webhook delivery, keyed by ``X-Razorpay-Event-Id`` for idempotency."""

    event_id = models.CharField(max_length=100, unique=True)
    type = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)
    processed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.type} {self.event_id}"


class UsageRecord(TenantScopedModel):
    """Ledger of reported usage; ``key`` makes ``entitlements.record_usage`` idempotent."""

    metric = models.CharField(max_length=32)
    amount = models.IntegerField()
    key = models.CharField(max_length=255)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["workspace", "key"], name="billing_usage_record_key"),
        ]

    def __str__(self) -> str:
        return f"{self.metric} {self.amount:+d} ({self.key})"
