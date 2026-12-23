"""Shared setup for the paid trial and auto-pay checkout tests (billing-paid-trial.md)."""

from datetime import timedelta

from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.billing import services, trial
from apps.billing.models import AutopayCheckout, BillingProfile, Subscription
from apps.tenants.factories import MembershipFactory, WorkspaceFactory
from common.roles import Role
from common.testing import make_api_client

from .helpers import MAHARASHTRA_PROFILE, checkout_signature, subscription_event, ts

COMPLETE_MONTHLY = 199_900  # GST off: what Razorpay charges and the price before GST
HALF_COMPLETE = 99_950  # the first month at 50% off (Step 0's add-on invoice)


def new_business(name: str = "Asha Traders", *, email: str | None = None, profile: bool = True):
    """A new workspace (awaiting payment) with an owner and, by default, a billing profile.
    Returns ``(workspace, owner)``."""
    owner = UserFactory(**({"email": email} if email else {}))
    workspace = WorkspaceFactory(name=name, created_by=owner)
    MembershipFactory(workspace=workspace, user=owner, role=Role.OWNER)
    if profile:
        BillingProfile.objects.update_or_create(workspace=workspace, defaults=MAHARASHTRA_PROFILE)
    return workspace, owner


def api(owner, workspace):
    return make_api_client(owner, workspace)


def buy_trial(workspace, fake, *, payment_id: str = "pay_trial0001") -> str:
    """Pay for the trial through checkout and verify; returns the order id."""
    session = trial.start_trial_checkout(workspace=workspace)
    fake.pay_order(session["order_id"], payment_id=payment_id)
    services.fulfil_order(session["order_id"], payment_id=payment_id)
    return session["order_id"]


def start_plan(workspace, plan: str = "complete", interval: str = "monthly") -> dict:
    return services.start_checkout(workspace=workspace, plan_slug=plan, interval=interval)


def checkout_for(session: dict) -> AutopayCheckout:
    return AutopayCheckout.objects.get(razorpay_subscription_id=session["subscription_id"])


def verify(client, subscription_id: str, payment_id: str = "pay_auth000001"):
    return client.post(
        "/api/v1/billing/subscription/verify/",
        {
            "razorpay_payment_id": payment_id,
            "razorpay_subscription_id": subscription_id,
            "razorpay_signature": checkout_signature(payment_id, subscription_id),
        },
        format="json",
    )


def event_for(fake, event: str, subscription_id: str, *, payment: dict | None = None, **entity):
    """A webhook body built from the fake's current subscription entity."""
    remote = fake.subscriptions[subscription_id]
    body = subscription_event(
        event,
        subscription_id,
        plan_id=remote["plan_id"],
        status=entity.pop("status", remote["status"]),
        current_start=entity.pop("current_start", remote.get("current_start")),
        current_end=entity.pop("current_end", remote.get("current_end")),
        payment=payment,
    )
    body["payload"]["subscription"]["entity"].update(entity)
    return body


def charge_payment(payment_id: str, amount: int, subscription_id: str) -> dict:
    return {
        "id": payment_id,
        "entity": "payment",
        "amount": amount,
        "currency": "INR",
        "status": "captured",
        "invoice_id": f"inv_{payment_id}",
        "subscription_id": subscription_id,
    }


def first_full_charge(fake, subscription_id: str, *, start, payment_id: str = "pay_full0001"):
    """Razorpay's first full charge at ``start_at``: the entity gets its first real period."""
    remote = fake.subscriptions[subscription_id]
    remote.update(
        status="active",
        paid_count=1,
        current_start=ts(start),
        current_end=ts(start + timedelta(days=30)),
    )
    return payment_id


def subscription_row(workspace) -> Subscription:
    return Subscription.objects.get(workspace=workspace)


def later(**kwargs):
    return timezone.now() + timedelta(**kwargs)
