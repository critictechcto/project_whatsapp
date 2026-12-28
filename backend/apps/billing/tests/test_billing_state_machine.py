"""The billing state machine, driven by the table in docs/contracts/billing-paid-trial.md
("State machine"). One case per cell: a starting state, an event (each delivered twice, as
Razorpay retries webhooks and tasks run again), and what must hold after it.

Columns of ``TABLE``: state, event, status after, invoices issued, grace after
(``none``/``set``/``same``). Access follows from the status (entitled: trialing, pending,
active; sending: anything but awaiting_payment) and is checked through ``entitlements``.
A paying customer never loses access to a late or repeated event; an unpaid path never gains
it."""

import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, entitlements, services, tasks
from apps.billing.models import AutopayCheckout, BillingOrder, Invoice, Subscription

from .helpers import (
    charge_prices_without_gst,
    make_active,
    make_razorpay_prepaid_active,
    post_webhook,
    subscription_event,
    ts,
)
from .paid_trial_helpers import (
    api,
    buy_trial,
    charge_payment,
    checkout_for,
    new_business,
    start_plan,
    verify,
)

pytestmark = pytest.mark.django_db

GRACE = services.PAYMENT_GRACE
ENTITLED = {"trialing", "pending", "active"}


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


@dataclass
class Ctx:
    workspace: object
    owner: object
    fake: object
    client: object
    sub_id: str = "sub_not_known_here"
    base: datetime = field(default_factory=timezone.now)
    starts_at: datetime | None = None
    change_id: str = ""
    counter: int = 0

    def event_id(self) -> str:
        self.counter += 1
        return f"evt_{self.counter}"

    def row(self) -> Subscription:
        return Subscription.objects.get(workspace=self.workspace)


# --- States -----------------------------------------------------------------------------------


def _paid_invoice(subscription, payment_id):
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment_id,
        issued_at=subscription.current_period_start,
        period_start=subscription.current_period_start,
        period_end=subscription.current_period_end,
        amount_paid_paise=199_900,
    )


def _legacy(ctx, *, status="active", paid=True, ended=False, **fields):
    """An activated auto-pay plan (Razorpay knows it). With ``ended`` its paid period has just
    ended, which is when a renewal is charged and a failure is reported; otherwise 25 paid
    days are left."""
    razorpay_id = f"sub_legacy_{ctx.workspace.pk.hex[:8]}"
    subscription = make_active(ctx.workspace, razorpay_id=razorpay_id)
    if ended:
        end = timezone.now() - timedelta(minutes=30)
        fields.update(current_period_start=end - timedelta(days=30), current_period_end=end)
    Subscription.objects.filter(pk=subscription.pk).update(
        provider="razorpay", status=status, **fields
    )
    subscription.refresh_from_db()
    if paid:
        _paid_invoice(subscription, f"pay_period_{ctx.workspace.pk.hex[:8]}")
    remote_status = {"halted": "halted", "cancelled": "cancelled", "expired": "completed"}
    ctx.fake.subscriptions[razorpay_id] = {
        "id": razorpay_id,
        "status": remote_status.get(status, "active"),
        "plan_id": "plan_test_complete_monthly",
        "paid_count": 1,
    }
    ctx.fake.invoices[razorpay_id] = []
    ctx.sub_id = subscription.razorpay_subscription_id


def _change_scheduled(ctx):
    """A paid full-price plan cancelled at period end, with an approved plan change."""
    session = start_plan(ctx.workspace)
    sub_id = session["subscription_id"]
    now = timezone.now()
    ctx.fake.authenticate_subscription(sub_id, status="active", payment_id="pay_first")
    ctx.fake.subscriptions[sub_id].update(
        paid_count=1, current_start=ts(now), current_end=ts(now + timedelta(days=30))
    )
    verify(api(ctx.owner, ctx.workspace), sub_id, "pay_first")
    services.cancel_subscription(workspace=ctx.workspace, at_period_end=True)
    change = start_plan(ctx.workspace, interval="annual")
    new_id = change["subscription_id"]
    ctx.fake.authenticate_subscription(new_id)
    autopay.confirm(checkout_for(change), ctx.fake.subscriptions[new_id])
    ctx.starts_at = checkout_for(change).starts_at
    ctx.base = ctx.starts_at
    ctx.change_id = new_id
    ctx.sub_id = sub_id


def _short_month(ctx):
    """A full-price plan confirmed at Checkout's return on our 30-day estimate, then
    Razorpay's charge for that payment says the cycle is 28 days (February)."""
    sub_id = start_plan(ctx.workspace)["subscription_id"]
    ctx.fake.authenticate_subscription(sub_id, status="active", payment_id="pay_first")
    verify(api(ctx.owner, ctx.workspace), sub_id, "pay_first")
    start = timezone.now().replace(microsecond=0)
    body = subscription_event(
        "subscription.charged",
        sub_id,
        plan_id=ctx.fake.subscriptions[sub_id]["plan_id"],
        current_start=ts(start),
        current_end=ts(start + timedelta(days=28)),
        payment=charge_payment("pay_first", 199_900, sub_id),
    )
    body["payload"]["subscription"]["entity"]["paid_count"] = 1
    post_webhook(ctx.client, body, event_id="setup-charged")
    ctx.sub_id = sub_id
    assert ctx.row().current_period_end == start + timedelta(days=28)


def setup_state(name, ctx):
    workspace = ctx.workspace
    if name == "awaiting":
        services.get_subscription(workspace)
    elif name == "awaiting_checkout":
        ctx.sub_id = start_plan(workspace)["subscription_id"]
    elif name == "trial_paid":
        buy_trial(workspace, ctx.fake)
    elif name == "trial_free":
        services.get_subscription(workspace)
        Subscription.objects.filter(workspace=workspace).update(
            status="trialing", trial_ends_at=timezone.now() + timedelta(days=14)
        )
    elif name == "trial_checkout":
        buy_trial(workspace, ctx.fake)
        ctx.sub_id = start_plan(workspace)["subscription_id"]
    elif name == "retry":
        _legacy(ctx, ended=True)
        post_webhook(
            ctx.client, subscription_event("subscription.pending", ctx.sub_id), event_id="setup"
        )
        assert ctx.row().status == "pending"
    elif name == "active_autopay":
        _legacy(ctx)
    elif name == "active_due":
        _legacy(ctx, ended=True)
    elif name == "active_unpaid":
        _legacy(ctx, paid=False)
    elif name == "active_prepaid":
        make_razorpay_prepaid_active(workspace, days_left=10)
    elif name == "offer_month":
        buy_trial(workspace, ctx.fake)
        session = start_plan(workspace)
        ctx.sub_id = session["subscription_id"]
        entity = ctx.fake.authenticate_subscription(ctx.sub_id)
        autopay.confirm(checkout_for(session), entity)
    elif name == "offer_month_due":
        setup_state("offer_month", ctx)
        # Its first full charge is due now (the discounted month has just ended).
        Subscription.objects.filter(workspace=workspace).update(
            current_period_end=timezone.now() - timedelta(minutes=30)
        )
    elif name == "active_short_month":
        _short_month(ctx)
    elif name == "active_no_end":
        _legacy(ctx)
        Subscription.objects.filter(workspace=workspace).update(current_period_end=None)
        start = timezone.now() - timedelta(days=3)
        ctx.fake.subscriptions[ctx.sub_id].update(
            current_start=ts(start), current_end=ts(start + timedelta(days=30))
        )
    elif name == "active_cancelling":
        _legacy(ctx, cancel_at_period_end=True)
    elif name == "active_with_change":
        _change_scheduled(ctx)
    elif name == "change_pending":
        _change_scheduled(ctx)
        autopay.end_cancelled_autopay(now=ctx.starts_at + timedelta(minutes=1))
        ctx.sub_id = ctx.change_id
        assert ctx.row().status == "pending"
    elif name == "halted_running":
        # Halted while its period end is still ahead (that period was never paid).
        _legacy(ctx, status="halted", paid=False)
    elif name in ("halted", "cancelled", "expired"):
        _legacy(ctx, status=name, ended=True)
    else:
        raise AssertionError(name)


# --- Events ----------------------------------------------------------------------------------


def _plan_id(ctx):
    remote = ctx.fake.subscriptions.get(ctx.sub_id) or {}
    return remote.get("plan_id", "plan_test_complete_monthly")


def _webhook(ctx, event, *, status, paid_count, payment=None, current=True):
    # Razorpay's event time: the state's own "now" (a plan change's start), never earlier.
    happened = max(timezone.now(), ctx.base) + timedelta(seconds=1)
    start = timezone.now().replace(microsecond=0) + timedelta(minutes=1)
    body = subscription_event(
        event,
        ctx.sub_id,
        plan_id=_plan_id(ctx),
        status=status,
        current_start=ts(start) if current else None,
        current_end=ts(start + timedelta(days=31)) if current else None,
        payment=payment,
    )
    body["payload"]["subscription"]["entity"]["paid_count"] = paid_count
    body["created_at"] = ts(happened)
    post_webhook(ctx.client, body, event_id=ctx.event_id())


def _payment(ctx, status="captured"):
    payment = charge_payment(f"pay_evt_{ctx.workspace.pk.hex[:8]}", 199_900, ctx.sub_id)
    payment["status"] = status
    # Razorpay knows the payment (a refund of it can be made).
    ctx.fake.payment_by_id.setdefault(
        payment["id"], {"id": payment["id"], "amount": 199_900, "status": "captured"}
    )
    return payment


def run_event(name, ctx):
    if name == "authenticated":
        _webhook(
            ctx, "subscription.authenticated", status="authenticated", paid_count=0, current=False
        )
    elif name == "activated":
        _webhook(ctx, "subscription.activated", status="active", paid_count=1)
    elif name == "charged":
        _webhook(ctx, "subscription.charged", status="active", paid_count=1, payment=_payment(ctx))
    elif name == "charged_uncaptured":
        _webhook(
            ctx,
            "subscription.charged",
            status="active",
            paid_count=1,
            payment=_payment(ctx, "failed"),
        )
    elif name in ("pending", "halted", "cancelled", "completed"):
        _webhook(ctx, f"subscription.{name}", status=name, paid_count=1, current=False)
    elif name == "verify_paid":
        if ctx.fake.subscriptions[ctx.sub_id]["status"] == "created":
            checkout = AutopayCheckout.objects.get(razorpay_subscription_id=ctx.sub_id)
            ctx.fake.authenticate_subscription(
                ctx.sub_id,
                status="authenticated" if checkout.is_offer else "active",
                payment_id="pay_verify",
            )
        verify(api(ctx.owner, ctx.workspace), ctx.sub_id, "pay_verify")
    elif name == "checkout_started":
        with contextlib.suppress(services.SubscriptionAlreadyActive):
            start_plan(ctx.workspace, plan="seller")
    elif name == "checkout_then_pending":
        session = start_plan(ctx.workspace, plan="seller")
        ctx.sub_id = session["subscription_id"]
        _webhook(ctx, "subscription.pending", status="pending", paid_count=0, current=False)
    elif name == "abandoned":
        AutopayCheckout.objects.filter(razorpay_subscription_id=ctx.sub_id).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        tasks.reconcile_autopay_checkouts()
    elif name in ("owner_cancel_now", "owner_cancel_end"):
        with contextlib.suppress(services.BillingUnavailable):
            services.cancel_subscription(
                workspace=ctx.workspace, at_period_end=name == "owner_cancel_end"
            )
    elif name == "trial_order_paid":
        with contextlib.suppress(Exception):
            buy_trial(ctx.workspace, ctx.fake, payment_id=f"pay_t_{ctx.counter}")
        ctx.counter += 1
    elif name == "older_tab_paid":
        # Two checkout tabs during a retry; the older one is paid anyway (run once).
        first = start_plan(ctx.workspace, plan="seller")["subscription_id"]
        start_plan(ctx.workspace, plan="marketer")
        ctx.sub_id = first
        payment_id = _payment(ctx)["id"]
        ctx.fake.authenticate_subscription(first, status="active", payment_id=payment_id)
        _webhook(ctx, "subscription.charged", status="active", paid_count=1, payment=_payment(ctx))
    elif name == "charged_next_cycle":
        # A renewal charge for the cycle after the running period.
        start = ctx.row().current_period_end
        body = subscription_event(
            "subscription.charged",
            ctx.sub_id,
            plan_id=_plan_id(ctx),
            current_start=ts(start),
            current_end=ts(start + timedelta(days=30)),
            payment=_payment(ctx),
        )
        body["payload"]["subscription"]["entity"]["paid_count"] = 2
        post_webhook(ctx.client, body, event_id=ctx.event_id())
    elif name == "change_charged_early":
        _charge_change_early(ctx)
        autopay.end_cancelled_autopay(now=ctx.starts_at + timedelta(minutes=1))
    elif name == "trial_paid_again":
        _pay_a_second_trial_order(ctx)
    elif name == "safety_net":
        autopay.end_cancelled_autopay(now=timezone.now() + timedelta(hours=3))
    elif name == "grace_expiry":
        autopay.end_cancelled_autopay(now=ctx.base + GRACE + timedelta(hours=1))
    elif name == "trial_expiry":
        services.expire_trials(now=timezone.now() + timedelta(days=30))
    elif name == "prepaid_expiry":
        services.expire_prepaid(now=timezone.now() + timedelta(days=400))
    elif name == "period_end":
        row = ctx.row()
        ctx.fake.subscriptions.setdefault(ctx.sub_id, {"id": ctx.sub_id})["status"] = "cancelled"
        autopay.end_cancelled_autopay(now=row.current_period_end + timedelta(minutes=1))
    elif name.startswith("change_due_"):
        new = ctx.fake.subscriptions[ctx.change_id]
        if name == "change_due_paid":
            new.update(
                status="active",
                paid_count=1,
                current_start=ts(ctx.starts_at),
                current_end=ts(ctx.starts_at + timedelta(days=365)),
            )
        elif name == "change_due_ended":
            new["status"] = "halted"
            ctx.fake.subscriptions[ctx.sub_id]["status"] = "cancelled"
        autopay.end_cancelled_autopay(now=ctx.starts_at + timedelta(minutes=1))
    else:
        raise AssertionError(name)


def _charge_change_early(ctx):
    """Razorpay takes the approved change's first charge now, long before its start."""
    checkout = AutopayCheckout.objects.get(razorpay_subscription_id=ctx.change_id)
    amount = checkout.recurring_charge_paise
    payment_id = f"pay_early_{ctx.workspace.pk.hex[:8]}"
    end = ctx.starts_at + timedelta(days=365)
    ctx.fake.subscriptions[ctx.change_id].update(
        status="active", paid_count=1, current_start=ts(ctx.starts_at), current_end=ts(end)
    )
    ctx.fake.invoices[ctx.change_id] = [
        {
            "id": "inv_early",
            "status": "paid",
            "amount_paid": amount,
            "payment_id": payment_id,
            "paid_at": ts(timezone.now()),
            "billing_start": ts(ctx.starts_at),
            "billing_end": ts(end),
        }
    ]
    ctx.fake.payment_by_id[payment_id] = {
        "id": payment_id,
        "amount": amount,
        "status": "captured",
        "amount_refunded": 0,
    }
    body = subscription_event(
        "subscription.charged",
        ctx.change_id,
        plan_id=ctx.fake.subscriptions[ctx.change_id]["plan_id"],
        current_start=ts(ctx.starts_at),
        current_end=ts(end),
        payment=charge_payment(payment_id, amount, ctx.change_id),
    )
    body["payload"]["subscription"]["entity"]["paid_count"] = 1
    post_webhook(ctx.client, body, event_id=ctx.event_id())


def _pay_a_second_trial_order(ctx):
    """Another tab's trial order, paid after the first (a duplicate)."""
    ctx.counter += 1
    order_id = f"order_dup_{ctx.workspace.pk.hex[:8]}_{ctx.counter}"
    BillingOrder.objects.create(
        workspace=ctx.workspace,
        kind="trial",
        provider="razorpay",
        order_id=order_id,
        plan_id="complete",
        interval="monthly",
        amount_paise=9900,
        trial_price_paise=9900,
        trial_days=14,
        trial_discount_percent=50,
        trial_offer_days_after_trial=7,
    )
    payment_id = f"pay_dup_{ctx.counter}"
    ctx.fake.payment_by_id[payment_id] = {
        "id": payment_id,
        "amount": 9900,
        "status": "captured",
        "amount_refunded": 0,
    }
    services.fulfil_order(order_id, payment_id=payment_id)


# --- The table (mirrors docs/contracts/billing-paid-trial.md, "State machine") ---------------

TABLE = [
    # state, event, status after, invoices issued, grace after[, refunds]
    ("awaiting", "checkout_started", "awaiting_payment", 0, "none"),
    ("awaiting", "charged", "awaiting_payment", 0, "none"),  # unknown subscription: ignored
    ("awaiting", "trial_order_paid", "trialing", 1, "none"),
    ("awaiting", "owner_cancel_now", "awaiting_payment", 0, "none"),
    ("awaiting", "owner_cancel_end", "awaiting_payment", 0, "none"),
    ("awaiting", "trial_expiry", "awaiting_payment", 0, "none"),
    ("awaiting", "grace_expiry", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "authenticated", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "activated", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "charged", "active", 1, "none"),
    ("awaiting_checkout", "charged_uncaptured", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "pending", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "halted", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "cancelled", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "completed", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "verify_paid", "active", 1, "none"),
    ("awaiting_checkout", "abandoned", "awaiting_payment", 0, "none"),
    ("awaiting_checkout", "owner_cancel_now", "awaiting_payment", 0, "none"),
    ("trial_paid", "checkout_started", "pending", 0, "none"),
    ("trial_paid", "trial_paid_again", "trialing", 0, "none", 1),
    ("trial_paid", "owner_cancel_end", "trialing", 0, "none"),
    ("trial_paid", "owner_cancel_now", "cancelled", 0, "none"),
    ("trial_paid", "trial_expiry", "expired", 0, "none"),
    ("trial_paid", "grace_expiry", "trialing", 0, "none"),
    ("trial_paid", "charged", "trialing", 0, "none"),  # unknown subscription: ignored
    ("trial_free", "checkout_started", "pending", 0, "none"),
    ("trial_free", "trial_expiry", "expired", 0, "none"),
    ("trial_checkout", "authenticated", "pending", 0, "none"),
    ("trial_checkout", "verify_paid", "active", 1, "none"),
    ("trial_checkout", "charged_uncaptured", "pending", 0, "none"),
    ("trial_checkout", "pending", "pending", 0, "none"),
    ("trial_checkout", "halted", "pending", 0, "none"),
    ("trial_checkout", "cancelled", "trialing", 0, "none"),
    ("trial_checkout", "abandoned", "trialing", 0, "none"),
    ("trial_checkout", "owner_cancel_end", "trialing", 0, "none"),
    ("trial_checkout", "owner_cancel_now", "cancelled", 0, "none"),
    ("trial_checkout", "trial_expiry", "expired", 0, "none"),
    ("trial_checkout", "grace_expiry", "pending", 0, "none"),
    ("retry", "authenticated", "pending", 0, "same"),
    ("retry", "activated", "pending", 0, "same"),
    ("retry", "charged", "active", 1, "none"),
    ("retry", "charged_uncaptured", "pending", 0, "same"),
    ("retry", "pending", "pending", 0, "same"),
    ("retry", "halted", "halted", 0, "none"),
    ("retry", "cancelled", "expired", 0, "none"),
    ("retry", "checkout_started", "pending", 0, "same"),
    ("retry", "owner_cancel_now", "cancelled", 0, "none"),
    ("retry", "owner_cancel_end", "cancelled", 0, "none"),
    ("retry", "grace_expiry", "halted", 0, "none"),
    # An older tab paid during the retry is refunded (L1), never granted.
    ("retry", "older_tab_paid", "pending", 0, "same", 1),
    ("change_pending", "activated", "pending", 0, "same"),
    ("change_pending", "charged", "active", 1, "none"),
    ("change_pending", "pending", "pending", 0, "same"),
    ("change_pending", "halted", "halted", 0, "none"),
    ("change_pending", "cancelled", "cancelled", 0, "none"),
    ("change_pending", "checkout_started", "pending", 0, "same"),
    ("change_pending", "grace_expiry", "halted", 0, "none"),
    ("change_pending", "completed", "cancelled", 0, "none"),
    ("active_autopay", "authenticated", "active", 0, "none"),
    ("active_autopay", "activated", "active", 0, "none"),
    ("active_autopay", "charged", "active", 1, "none"),
    ("active_autopay", "charged_uncaptured", "active", 0, "none"),
    # A failure for a period that is paid and running is stale (e.g. redelivered): ignored.
    ("active_autopay", "pending", "active", 0, "none"),
    ("active_autopay", "halted", "active", 0, "none"),
    ("active_autopay", "cancelled", "active", 0, "none"),
    ("active_autopay", "completed", "active", 0, "none"),
    ("active_autopay", "checkout_started", "active", 0, "none"),
    ("active_autopay", "owner_cancel_end", "active", 0, "none"),
    ("active_autopay", "owner_cancel_now", "cancelled", 0, "none"),
    ("active_autopay", "grace_expiry", "active", 0, "none"),
    ("active_autopay", "trial_expiry", "active", 0, "none"),
    ("active_autopay", "safety_net", "active", 0, "none"),
    ("active_due", "pending", "pending", 0, "set"),
    ("active_due", "halted", "halted", 0, "none"),
    ("active_due", "charged", "active", 1, "none"),
    ("active_due", "safety_net", "pending", 0, "set"),
    ("active_due", "cancelled", "expired", 0, "none"),
    ("active_due", "completed", "expired", 0, "none"),
    # Our 30-day estimate replaced by Razorpay's 28-day cycle for the same payment (L5).
    ("active_short_month", "cancelled", "active", 0, "none"),
    ("active_short_month", "pending", "active", 0, "none"),
    # An active row with no period end gets Razorpay's paid period (L6), never ended.
    ("active_no_end", "safety_net", "active", 0, "none"),
    ("active_unpaid", "cancelled", "cancelled", 0, "none"),
    ("active_unpaid", "halted", "halted", 0, "none"),
    ("active_prepaid", "checkout_started", "active", 0, "none"),
    ("active_prepaid", "owner_cancel_end", "active", 0, "none"),
    ("active_prepaid", "owner_cancel_now", "cancelled", 0, "none"),
    ("active_prepaid", "prepaid_expiry", "expired", 0, "none"),
    ("active_prepaid", "charged", "active", 0, "none"),  # unknown subscription: ignored
    ("offer_month", "authenticated", "active", 0, "none"),
    ("offer_month", "activated", "active", 0, "none"),
    ("offer_month", "cancelled", "active", 0, "none"),
    ("offer_month", "pending", "active", 0, "none"),
    ("offer_month", "halted", "active", 0, "none"),
    ("offer_month", "charged", "active", 1, "none"),
    ("offer_month", "owner_cancel_end", "active", 0, "none"),
    ("offer_month", "owner_cancel_now", "cancelled", 0, "none"),
    ("offer_month", "grace_expiry", "active", 0, "none"),
    ("offer_month_due", "pending", "pending", 0, "set"),
    ("offer_month_due", "halted", "halted", 0, "none"),
    ("offer_month_due", "charged", "active", 1, "none"),
    ("offer_month_due", "safety_net", "pending", 0, "set"),
    ("offer_month_due", "cancelled", "expired", 0, "none"),
    ("active_cancelling", "halted", "active", 0, "none"),
    ("active_cancelling", "pending", "active", 0, "none"),
    ("active_cancelling", "cancelled", "active", 0, "none"),
    ("active_cancelling", "checkout_started", "active", 0, "none"),
    ("active_cancelling", "period_end", "cancelled", 0, "none"),
    ("active_cancelling", "charged", "active", 1, "none"),
    ("active_with_change", "cancelled", "active", 0, "none"),
    ("active_with_change", "change_due_paid", "active", 0, "none"),
    ("active_with_change", "change_due_unpaid", "pending", 0, "set"),
    ("active_with_change", "change_due_ended", "cancelled", 0, "none"),
    # A charge for a time inside the running period takes the usual path (moves the period).
    ("active_with_change", "charged", "active", 1, "none"),
    # A renewal for the cycle after it, while a change waits, would pay twice for that time.
    ("active_with_change", "charged_next_cycle", "active", 0, "none", 1),
    ("active_with_change", "pending", "active", 0, "none"),
    ("active_with_change", "halted", "active", 0, "none"),
    # The change's first charge taken long before its start, invoiced once at it (L2).
    ("active_with_change", "change_charged_early", "active", 1, "none"),
    ("halted", "authenticated", "halted", 0, "none"),
    ("halted", "activated", "halted", 0, "none"),
    ("halted", "pending", "halted", 0, "none"),
    ("halted", "charged", "active", 1, "none"),
    ("halted", "cancelled", "expired", 0, "none"),
    ("halted", "checkout_started", "halted", 0, "none"),
    ("halted", "checkout_then_pending", "halted", 0, "none"),
    ("halted", "owner_cancel_now", "cancelled", 0, "none"),
    ("halted", "completed", "expired", 0, "none"),
    ("halted_running", "cancelled", "cancelled", 0, "none"),
    ("halted_running", "completed", "cancelled", 0, "none"),
    ("cancelled", "activated", "cancelled", 0, "none"),
    ("cancelled", "pending", "cancelled", 0, "none"),
    ("cancelled", "halted", "cancelled", 0, "none"),
    ("cancelled", "charged", "active", 1, "none"),  # a delayed paid charge: runs to its end
    ("cancelled", "checkout_started", "cancelled", 0, "none"),
    ("expired", "activated", "expired", 0, "none"),
    ("expired", "pending", "expired", 0, "none"),
    ("expired", "charged", "active", 1, "none"),
    ("expired", "trial_expiry", "expired", 0, "none"),
]


@pytest.mark.parametrize(
    "state, event, status, invoices, grace, refunds",
    [(*row, 0) if len(row) == 5 else row for row in TABLE],
    ids=[f"{row[0]}--{row[1]}" for row in TABLE],
)
def test_state_machine(
    fake_razorpay,
    client,
    django_capture_on_commit_callbacks,
    state,
    event,
    status,
    invoices,
    grace,
    refunds,
):
    workspace, owner = new_business(f"{state} {event}")
    ctx = Ctx(workspace=workspace, owner=owner, fake=fake_razorpay, client=client)
    setup_state(state, ctx)
    before = ctx.row()
    invoices_before = Invoice.objects.filter(workspace=workspace).count()
    refunds_before = len(fake_razorpay.calls_to("refund_payment"))

    with django_capture_on_commit_callbacks(execute=True):
        run_event(event, ctx)
    if event not in ("checkout_then_pending", "trial_paid_again", "older_tab_paid"):
        with django_capture_on_commit_callbacks(execute=True):
            run_event(event, ctx)  # delivered (or run) twice
    assert len(fake_razorpay.calls_to("refund_payment")) - refunds_before == refunds

    after = ctx.row()
    assert after.status == status, (state, event, after.status)
    assert Invoice.objects.filter(workspace=workspace).count() - invoices_before == invoices
    if grace == "none":
        assert after.payment_grace_ends_at is None
    elif grace == "set":
        assert after.payment_grace_ends_at is not None
    else:
        assert after.payment_grace_ends_at == before.payment_grace_ends_at
    entitlements.clear_cache(workspace)
    granted = entitlements.get_entitlements(workspace)
    assert (not granted.restricted) == (status in ENTITLED)
    assert entitlements.can_send(workspace) == (status in ENTITLED)
    assert entitlements.send_block_reason(workspace) == (
        None
        if status in ENTITLED
        else "trial_required"
        if status == "awaiting_payment"
        else "plan_ended"
    )
    ended = ("halted", "cancelled", "expired")
    if status in ended and before.status not in ended:
        # Access ended now: when is recorded, so queued messages from before never go out.
        assert after.access_ended_at is not None
    if status in ended and before.status in ended and before.access_ended_at:
        # Already ended: the moment it ended doesn't move.
        assert after.access_ended_at == before.access_ended_at
    if (
        before.status == after.status == "active"
        and before.razorpay_subscription_id == after.razorpay_subscription_id
        and before.current_period_end is not None
    ):
        # A paying customer's paid period never shrinks because of a late or repeated event.
        assert after.current_period_end >= before.current_period_end


def test_the_table_covers_every_state_and_event_of_the_contract():
    states = {row[0] for row in TABLE}
    events = {row[1] for row in TABLE}
    assert states >= {
        "awaiting",
        "awaiting_checkout",
        "trial_paid",
        "trial_free",
        "trial_checkout",
        "retry",
        "change_pending",
        "active_autopay",
        "active_due",
        "active_prepaid",
        "offer_month",
        "offer_month_due",
        "active_cancelling",
        "active_with_change",
        "active_short_month",
        "active_no_end",
        "halted_running",
        "halted",
        "cancelled",
        "expired",
    }
    assert events >= {
        "authenticated",
        "activated",
        "charged",
        "charged_uncaptured",
        "pending",
        "halted",
        "cancelled",
        "completed",
        "checkout_started",
        "abandoned",
        "verify_paid",
        "change_due_paid",
        "change_due_unpaid",
        "change_due_ended",
        "grace_expiry",
        "trial_expiry",
        "prepaid_expiry",
        "period_end",
        "owner_cancel_now",
        "owner_cancel_end",
        "trial_order_paid",
        "trial_paid_again",
        "safety_net",
        "older_tab_paid",
        "change_charged_early",
        "charged_next_cycle",
    }
