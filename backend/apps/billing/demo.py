"""Demo billing data for ``manage.py seed_demo``: a paid Complete trial (so the demo workspace can
send and shows the first-month offer), a billing profile and two paid invoices. Idempotent."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import invoices, services, trial
from .models import BillingOrder, BillingProvider, Invoice, Subscription, TrialPurchase

# Sample Maharashtra GSTIN with a valid check character (not a real business of ours).
DEMO_GSTIN = "27AAPFU0939F1ZV"
# Demo invoices only: what they show as paid when the plan's Razorpay price can't be read (no
# Razorpay keys or plan ids in dev). Real prices always come from Razorpay.
DEMO_FALLBACK_PRICE_PAISE = 1_999_00


def _demo_amount_paid(subscription, state_code: str) -> int:
    try:
        return services.checkout_total_paise(subscription.plan, subscription.interval, state_code)
    except services.PlanUnavailable:
        return invoices.compute_gst(
            DEMO_FALLBACK_PRICE_PAISE,
            buyer_state_code=state_code,
            seller_state_code=settings.BILLING_SELLER_STATE_CODE,
            rate_percent=services.gst_rate_percent(),
        ).total_paise


def seed(workspace) -> None:
    subscription = services.get_subscription(workspace)

    profile = services.get_billing_profile(workspace)
    if not profile.legal_name:
        profile.legal_name = f"{workspace.name} Private Limited"
        profile.gstin = DEMO_GSTIN
        profile.email = "accounts@example.com"
        profile.address_line1 = "4th Floor, Andheri Kurla Road"
        profile.address_line2 = "Andheri East"
        profile.city = "Mumbai"
        profile.state_code = DEMO_GSTIN[:2]
        profile.postal_code = "400069"
        profile.full_clean()
        profile.save()

    now = timezone.now()
    _seed_paid_trial(workspace, subscription, profile.state_code, now)
    amount_paid = None
    for index, months_ago in enumerate((2, 1), start=1):
        payment_id = f"pay_demo{workspace.pk.hex[:12]}{index}"
        if Invoice.objects.filter(payment_id=payment_id).exists():
            continue
        if amount_paid is None:
            amount_paid = _demo_amount_paid(subscription, profile.state_code)
        period_start = now - timedelta(days=30 * months_ago)
        services.create_paid_invoice(
            subscription=subscription,
            payment_id=payment_id,
            issued_at=period_start,
            period_start=period_start,
            period_end=period_start + timedelta(days=30),
            amount_paid_paise=amount_paid,
        )


def _seed_paid_trial(workspace, subscription, state_code: str, now) -> None:
    """A new workspace awaits payment; the demo one gets a paid trial (no Razorpay, no email)."""
    if subscription.status != Subscription.Status.AWAITING_PAYMENT:
        return
    if TrialPurchase.objects.filter(workspace=workspace).exists():
        return
    row = trial.trial_settings()
    order = BillingOrder.objects.create(
        workspace=workspace,
        kind=BillingOrder.Kind.TRIAL,
        provider=BillingProvider.RAZORPAY,
        order_id=f"order_demotrial{workspace.pk.hex[:12]}",
        plan=subscription.plan,
        interval=Subscription.Interval.MONTHLY,
        amount_paise=trial.trial_amount_paise(row.trial_price_paise, state_code),
        status=BillingOrder.Status.PAID,
        payment_id=f"pay_demotrial{workspace.pk.hex[:12]}",
        paid_at=now,
        period_start=now,
        period_end=now + timedelta(days=row.trial_days),
        trial_price_paise=row.trial_price_paise,
        trial_days=row.trial_days,
        trial_discount_percent=row.first_month_discount_percent,
        trial_offer_days_after_trial=row.offer_days_after_trial,
    )
    trial_ends_at = now + timedelta(days=row.trial_days)
    TrialPurchase.objects.create(
        workspace=workspace,
        workspace_id_copy=workspace.pk,
        billing_order=order,
        price_paise=row.trial_price_paise,
        amount_paise=order.amount_paise,
        trial_days=row.trial_days,
        discount_percent=row.first_month_discount_percent,
        offer_days_after_trial=row.offer_days_after_trial,
        trial_started_at=now,
        trial_ends_at=trial_ends_at,
        offer_ends_at=trial_ends_at + timedelta(days=row.offer_days_after_trial),
        started_email_sent_at=now,
    )
    subscription.status = Subscription.Status.TRIALING
    subscription.trial_ends_at = trial_ends_at
    subscription.current_period_start = now
    subscription.save()
