from django import forms
from django.contrib import admin

from . import prices, promo_codes
from .invoices import format_inr
from .models import (
    AutopayCheckout,
    BillingOrder,
    BillingProfile,
    Invoice,
    Plan,
    RazorpayEvent,
    RazorpayPlan,
    StrayPayment,
    Subscription,
    TrialPurchase,
    TrialSettings,
    UsageRecord,
)
from .promo_admin import rupees
from .razorpay import RazorpayError

PLAN_ID_FIELDS = (("monthly", "razorpay_plan_id_monthly"), ("annual", "razorpay_plan_id_annual"))
NOT_FOUND_MESSAGE = (
    "Razorpay has no plan with this id. Check that it was created in the same mode (test or "
    "live) as RAZORPAY_ENV."
)
UNREACHABLE_MESSAGE = "Razorpay couldn't be reached to check this plan. Try again."


class PlanAdminForm(forms.ModelForm):
    """Prices come from Razorpay: each Razorpay plan id is fetched and checked on save."""

    class Meta:
        model = Plan
        fields = (
            "slug",
            "name",
            "razorpay_plan_id_monthly",
            "razorpay_plan_id_annual",
            "limits",
            "features",
            "is_active",
            "sort_order",
        )

    def clean(self):
        cleaned = super().clean()
        self.razorpay_plans: dict[str, tuple[str, dict]] = {}
        for interval, field in PLAN_ID_FIELDS:
            plan_id = (cleaned.get(field) or "").strip()
            if field in cleaned:
                cleaned[field] = plan_id
            if not plan_id:
                continue
            try:
                fields = prices.check_plan_id(plan_id, interval)
            except prices.RazorpayPlanNotFound:
                self.add_error(field, NOT_FOUND_MESSAGE)
            except prices.PlanPriceNotConfigured as exc:
                self.add_error(field, str(exc))
            except RazorpayError:
                self.add_error(field, UNREACHABLE_MESSAGE)
            else:
                self.razorpay_plans[interval] = (plan_id, fields)
        return cleaned


def _razorpay_plan_summary(plan: Plan, interval: str) -> str:
    if not plan.razorpay_plan_id(interval):
        return "Not set: can't be bought"
    try:
        snapshot = prices.razorpay_plan(plan, interval)
    except prices.PlanPriceNotConfigured as exc:
        return f"Unavailable: {exc}"
    except RazorpayError:
        return "Razorpay unreachable"
    price = prices.base_price_paise(snapshot.amount_paise)
    text = f"{format_inr(snapshot.amount_paise)} charged ({format_inr(price)} before GST)"
    if snapshot.item_name:
        text += f" - {snapshot.item_name}"
    if not plan.configured_razorpay_plan_id(interval):
        text += " [id from RAZORPAY_PLAN_IDS]"
    return text


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    form = PlanAdminForm
    list_display = ("slug", "name", "monthly_razorpay_plan", "annual_razorpay_plan", "is_active")
    ordering = ("sort_order",)
    readonly_fields = ("monthly_razorpay_plan", "annual_razorpay_plan")

    @admin.display(description="Monthly (Razorpay)")
    def monthly_razorpay_plan(self, obj: Plan) -> str:
        return _razorpay_plan_summary(obj, "monthly") if obj and obj.pk else "-"

    @admin.display(description="Annual (Razorpay)")
    def annual_razorpay_plan(self, obj: Plan) -> str:
        return _razorpay_plan_summary(obj, "annual") if obj and obj.pk else "-"

    def has_delete_permission(self, request, obj=None) -> bool:
        # Removing the only plan of a promo code would open the code to every plan.
        if obj is not None and obj.promo_codes.exists():
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change) -> None:
        super().save_model(request, obj, form, change)
        for interval, (plan_id, fields) in getattr(form, "razorpay_plans", {}).items():
            prices.assign(obj, interval, plan_id, fields)


@admin.register(RazorpayPlan)
class RazorpayPlanAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "plan",
        "interval",
        "item_name",
        "amount_paise",
        "currency",
        "period",
        "period_interval",
        "fetched_at",
    )
    list_filter = ("plan", "interval")
    search_fields = ("id", "item_name")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    """Billing state is read-only here: it changes only through ``apps.billing.transitions``
    (payments, webhooks, the scheduled tasks). To end a workspace's access by hand, select it
    and run "End access now"; to give access, the business pays (or a refund/credit is handled
    in Razorpay). Limits on a plan are edited on the plan."""

    list_display = (
        "workspace",
        "plan",
        "status",
        "interval",
        "trial_ends_at",
        "current_period_end",
        "payment_grace_ends_at",
    )
    list_filter = ("status", "provider", "plan", "interval")
    raw_id_fields = ("workspace",)
    readonly_fields = (
        "plan",
        "status",
        "interval",
        "trial_ends_at",
        "current_period_start",
        "current_period_end",
        "cancel_at_period_end",
        "payment_grace_ends_at",
        "last_charged_at",
        "provider",
        "prepaid",
        "checkout_plan",
        "checkout_interval",
        "razorpay_subscription_id",
        "razorpay_customer_id",
        "activated_at",
        "renewal_reminder_key",
    )
    actions = ("end_access_now",)

    @admin.action(description="End access now (cancelled; nothing is refunded)")
    def end_access_now(self, request, queryset):
        from django.db import transaction

        from . import entitlements, transitions

        ended = 0
        for subscription in queryset:
            with transaction.atomic():
                locked = Subscription.objects.select_for_update().get(pk=subscription.pk)
                if locked.status in transitions.ENDED:
                    continue
                transitions.end_access(locked, Subscription.Status.CANCELLED)
                locked.save()
            entitlements.clear_cache(subscription.workspace)
            ended += 1
        self.message_user(request, f"Ended access for {ended} workspace(s).")


@admin.register(BillingProfile)
class BillingProfileAdmin(admin.ModelAdmin):
    list_display = ("workspace", "legal_name", "gstin", "state_code")
    raw_id_fields = ("workspace",)


class RupeeAmountsMixin:
    """Shows an existing row's ``*_paise`` fields in rupees (``paise_fields``: field to display
    method). The add form keeps the model's own fields, without those of a promo code."""

    paise_fields: dict[str, str] = {}
    promo_fields: tuple[str, ...] = ()

    def get_exclude(self, request, obj=None):
        hidden = self.promo_fields if obj is None else tuple(self.paise_fields)
        return (*(super().get_exclude(request, obj) or ()), *hidden)

    def get_readonly_fields(self, request, obj=None):
        fields = tuple(super().get_readonly_fields(request, obj))
        return fields if obj is None else (*fields, *self.paise_fields.values())


@admin.register(Invoice)
class InvoiceAdmin(RupeeAmountsMixin, admin.ModelAdmin):
    list_display = (
        "number",
        "workspace",
        "status",
        "issued_at",
        "promo_code",
        "full_price",
        "discount",
        "total",
    )
    list_filter = ("status", "financial_year")
    list_select_related = ("workspace",)
    search_fields = ("number", "payment_id", "promo_code")
    raw_id_fields = ("workspace", "subscription")
    promo_fields = ("promo_code", "list_price_paise", "discount_paise")
    paise_fields = {
        "list_price_paise": "full_price",
        "discount_paise": "discount",
        "subtotal_paise": "subtotal",
        "cgst_paise": "cgst",
        "sgst_paise": "sgst",
        "igst_paise": "igst",
        "total_paise": "total",
    }
    full_price = rupees("list_price_paise", "Full price")
    discount = rupees("discount_paise", "Discount")
    subtotal = rupees("subtotal_paise", "Subtotal")
    cgst = rupees("cgst_paise", "CGST")
    sgst = rupees("sgst_paise", "SGST")
    igst = rupees("igst_paise", "IGST")
    total = rupees("total_paise", "Total")

    def has_change_permission(self, request, obj=None) -> bool:
        return False


class PromoCodeUseFilter(admin.SimpleListFilter):
    title = "promo code"
    parameter_name = "promo"

    def lookups(self, request, model_admin):
        return (
            ("yes", "With a promo code"),
            ("no", "Without a promo code"),
            ("not_counted", "Paid, but not counted as a use"),
        )

    def queryset(self, request, queryset):
        if self.value() == "not_counted":
            return queryset.filter(pk__in=promo_codes.paid_without_use().values("pk"))
        if self.value() in ("yes", "no"):
            return queryset.filter(promo_code__isnull=self.value() == "no")
        return queryset


@admin.register(BillingOrder)
class BillingOrderAdmin(RupeeAmountsMixin, admin.ModelAdmin):
    list_display = (
        "order_id",
        "kind",
        "workspace",
        "plan",
        "interval",
        "promo_code",
        "full_price",
        "discount",
        "amount",
        "status",
        "paid_at",
        "created_at",
    )
    list_filter = ("status", "kind", PromoCodeUseFilter, "provider", "plan", "interval")
    list_select_related = ("workspace", "plan", "promo_code")
    search_fields = ("order_id", "payment_id", "promo_code__code")
    raw_id_fields = ("workspace",)
    exclude = ("payment_session_id",)
    promo_fields = ("promo_code", "discount_percent", "list_price_paise", "discount_paise")
    paise_fields = {
        "list_price_paise": "full_price",
        "discount_paise": "discount",
        "amount_paise": "amount",
    }
    full_price = rupees("list_price_paise", "Full price")
    discount = rupees("discount_paise", "Discount")
    amount = rupees("amount_paise", "Amount charged")

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "promo_code_use") if obj is not None and obj.promo_code_id else fields

    @admin.display(description="Promo code use")
    def promo_code_use(self, obj: BillingOrder) -> str:
        if obj.status != BillingOrder.Status.PAID:
            return "Not paid"
        if promo_codes.paid_without_use().filter(pk=obj.pk).exists():
            return "Paid, but not counted as a use"
        return "Counted as a use"

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@admin.register(RazorpayEvent)
class RazorpayEventAdmin(admin.ModelAdmin):
    list_display = ("event_id", "type", "created_at", "processed_at")
    list_filter = ("type",)

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@admin.register(UsageRecord)
class UsageRecordAdmin(admin.ModelAdmin):
    list_display = ("workspace", "metric", "amount", "key", "created_at")
    raw_id_fields = ("workspace",)


@admin.register(StrayPayment)
class StrayPaymentAdmin(admin.ModelAdmin):
    """Payments taken on Razorpay subscriptions we no longer honour; refunded automatically
    (retried every 10 minutes). One without a refund id needs a look."""

    list_display = ("payment_id", "workspace", "reason", "refund_id", "refunded_at", "last_error")
    list_filter = ("reason",)
    search_fields = ("payment_id", "razorpay_subscription_id", "refund_id")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


@admin.register(TrialSettings)
class TrialSettingsAdmin(admin.ModelAdmin):
    """One row: the trial's price, length and first-month offer. Changes apply to new purchases
    only; every purchase keeps the values it was sold with."""

    list_display = (
        "__str__",
        "trial_price",
        "trial_days",
        "first_month_discount_percent",
        "offer_days_after_trial",
        "trial_on_sale",
        "updated_at",
    )
    fields = (
        "trial_on_sale",
        "trial_price_paise",
        "trial_price",
        "trial_days",
        "first_month_discount_percent",
        "offer_days_after_trial",
    )
    readonly_fields = ("trial_price",)
    trial_price = rupees("trial_price_paise", "Trial price (before GST)")

    def has_add_permission(self, request) -> bool:
        return not TrialSettings.objects.exists() and super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def changelist_view(self, request, extra_context=None):
        from . import trial

        trial.trial_settings()  # the row always exists, with the defaults
        return super().changelist_view(request, extra_context)


@admin.register(TrialPurchase)
class TrialPurchaseAdmin(admin.ModelAdmin):
    list_display = (
        "trial_started_at",
        "workspace",
        "owner_email",
        "amount",
        "trial_days",
        "trial_ends_at",
        "discount_percent",
        "offer_ends_at",
        "offer_used_at",
    )
    list_select_related = ("workspace",)
    search_fields = ("owner_email", "workspace__name", "billing_order__order_id")
    amount = rupees("amount_paise", "Amount paid")

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields] + ["amount"]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class NeedsAttentionFilter(admin.SimpleListFilter):
    """Checkouts the owner should look at: a payment that didn't match or was refunded, and
    abandoned ones Razorpay hasn't confirmed as cancelled yet."""

    title = "needs attention"
    parameter_name = "attention"

    def lookups(self, request, model_admin):
        return (
            ("problem", "Payment problem (mismatch or refund)"),
            ("not_cancelled", "Given up, not yet cancelled at Razorpay"),
        )

    def queryset(self, request, queryset):
        from django.db.models import Q

        if self.value() == "problem":
            return queryset.filter(~Q(problem="") | Q(status=AutopayCheckout.Status.REFUNDED))
        if self.value() == "not_cancelled":
            return queryset.filter(razorpay_cancelled_at__isnull=True).filter(
                Q(status__in=(AutopayCheckout.Status.ABANDONED, AutopayCheckout.Status.REFUNDED))
                | ~Q(problem="")
            )
        return queryset


@admin.register(AutopayCheckout)
class AutopayCheckoutAdmin(admin.ModelAdmin):
    list_display = (
        "razorpay_subscription_id",
        "workspace",
        "plan",
        "interval",
        "discount_percent",
        "first_charge",
        "recurring_charge",
        "starts_at",
        "status",
        "problem",
        "created_at",
    )
    list_filter = (NeedsAttentionFilter, "status", "mechanism", "plan", "interval")
    list_select_related = ("workspace", "plan")
    search_fields = ("razorpay_subscription_id", "first_payment_id", "refund_id")
    first_charge = rupees("first_charge_paise", "Charged at approval")
    recurring_charge = rupees("recurring_charge_paise", "Charged each period")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
