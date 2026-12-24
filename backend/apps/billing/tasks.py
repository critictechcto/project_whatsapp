from celery import shared_task
from django.conf import settings
from django.utils import timezone

from common.mail import send_or_retry

from . import services
from .invoices import INDIA_TZ
from .models import Subscription


@shared_task(name="billing.expire_trials")
def expire_trials() -> int:
    """Hourly: trials that ended without an activated Razorpay subscription become expired."""
    return services.expire_trials()


@shared_task(name="billing.expire_prepaid")
def expire_prepaid() -> int:
    """Hourly: prepaid plans past their paid period become expired (or cancelled)."""
    return services.expire_prepaid()


@shared_task(name="billing.send_renewal_reminders")
def send_renewal_reminders() -> int:
    """Daily at 09:00 IST: email owners 7 days and 1 day before a prepaid plan ends."""
    return services.send_renewal_reminders()


def plans_link(workspace_id) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/app/w/{workspace_id}/billing/plans"


@shared_task(bind=True, name="billing.send_renewal_reminder_email")
def send_renewal_reminder_email(self, subscription_id: str, email: str, reminder_key: str) -> bool:
    """One renewal reminder. Skipped when the plan was renewed, cancelled or ended meanwhile."""
    subscription = (
        Subscription.objects.select_related("plan", "workspace").filter(pk=subscription_id).first()
    )
    if (
        subscription is None
        or subscription.renewal_reminder_key != reminder_key
        or subscription.status != Subscription.Status.ACTIVE
        or subscription.cancel_at_period_end
        or subscription.current_period_end is None
    ):
        return False
    ends_at = timezone.localtime(subscription.current_period_end, INDIA_TZ)
    days = services.renewal_reminder_days(subscription.current_period_end, timezone.now())
    annual = subscription.interval == Subscription.Interval.ANNUAL
    send_or_retry(
        self,
        to=email,
        template="billing_renewal_reminder",
        context={
            "workspace": subscription.workspace.name,
            "plan": subscription.plan.name,
            "interval": "year" if annual else "month",
            "ends_on": f"{ends_at:%d %b %Y}",
            "ends_tomorrow": days is not None and days <= 1,
            "email": email,
            "link": plans_link(subscription.workspace_id),
        },
        idempotency_key=f"renewal:{subscription.pk}:{reminder_key}:{email.lower()}"[:256],
    )
    return True


# --- Paid trial and auto-pay checkouts (docs/contracts/billing-paid-trial.md) ---------------

REFUND_RETRY_SECONDS = 300
REFUND_MAX_RETRIES = 12


@shared_task(name="billing.reconcile_autopay_checkouts")
def reconcile_autopay_checkouts() -> dict:
    """Every 10 minutes: settle auto-pay checkouts left ``created`` (confirm, refund or
    abandon) and refund trial orders paid twice."""
    from . import autopay

    return autopay.reconcile()


@shared_task(name="billing.end_cancelled_autopay")
def end_cancelled_autopay() -> dict:
    """Hourly: start approved plan changes and end auto-pay plans cancelled at period end."""
    from . import autopay

    return autopay.end_cancelled_autopay()


@shared_task(name="billing.send_trial_emails")
def send_trial_emails() -> int:
    """Daily at 09:00 IST: trial ending, offer ending and first charge upcoming."""
    from . import trial

    return trial.send_trial_emails()


@shared_task(bind=True, name="billing.refund_trial_order", max_retries=REFUND_MAX_RETRIES)
def refund_trial_order(self, order_pk: str) -> bool:
    """Refund a trial order that was paid but started no trial (once)."""
    from . import razorpay, trial

    try:
        return trial.refund_trial_order(order_pk)
    except razorpay.RazorpayError as exc:
        raise self.retry(exc=exc, countdown=REFUND_RETRY_SECONDS) from exc


@shared_task(bind=True, name="billing.refund_autopay_checkout", max_retries=REFUND_MAX_RETRIES)
def refund_autopay_checkout(self, checkout_pk: str, reason: str) -> bool:
    """Refund an auto-pay checkout's first payment that can't be honoured (once)."""
    from . import autopay, razorpay

    try:
        return autopay.refund_checkout(checkout_pk, reason)
    except razorpay.RazorpayError as exc:
        raise self.retry(exc=exc, countdown=REFUND_RETRY_SECONDS) from exc


@shared_task(bind=True, name="billing.refund_stray_payment", max_retries=REFUND_MAX_RETRIES)
def refund_stray_payment(self, payment_id: str, razorpay_subscription_id: str) -> str:
    """Refund a charge taken on an auto-pay checkout we gave up on (idempotent at Razorpay)."""
    from . import autopay, razorpay

    try:
        return autopay.refund_stray_payment(payment_id, razorpay_subscription_id)
    except razorpay.RazorpayError as exc:
        raise self.retry(exc=exc, countdown=REFUND_RETRY_SECONDS) from exc


TRIAL_EMAIL_TEMPLATES = {
    "trial_started": "billing_trial_started",
    "trial_ending": "billing_trial_ending",
    "offer_ending": "billing_offer_ending",
    "first_charge_upcoming": "billing_first_charge_upcoming",
}


@shared_task(bind=True, name="billing.send_trial_email")
def send_trial_email(self, kind: str, object_id: str, email: str, key: str) -> bool:
    """One paid-trial email; skipped when it no longer applies (a plan started, the offer was
    used, the plan was cancelled)."""
    from . import trial

    context = trial.email_context(kind, object_id, key, now=timezone.now())
    if context is None:
        return False
    send_or_retry(
        self,
        to=email,
        template=TRIAL_EMAIL_TEMPLATES[kind],
        context={**context, "email": email},
        idempotency_key=f"trial:{kind}:{object_id}:{key}:{email.lower()}"[:256],
    )
    return True
