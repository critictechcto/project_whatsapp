"""Final review (H1, M1-M3, L3, L4): lost webhooks and admin ends. Each test fails without its
fix (see the docstrings)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, services, tasks
from apps.billing.models import AutopayCheckout, Invoice, StrayPayment, Subscription
from apps.billing.razorpay import RazorpayError

from .helpers import charge_prices_without_gst, make_active, post_webhook, subscription_event, ts
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
    api,
    charge_payment,
    checkout_for,
    new_business,
    start_plan,
    subscription_row,
    verify,
)

pytestmark = pytest.mark.django_db

GRACE = services.PAYMENT_GRACE


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


def legacy(workspace, fake, *, ended_ago=None, **fields):
    """An activated auto-pay plan that Razorpay knows, with a paid invoice for its period."""
    razorpay_id = f"sub_l4_{workspace.pk.hex[:8]}"
    subscription = make_active(workspace, razorpay_id=razorpay_id)
    updates = {"provider": "razorpay", **fields}
    if ended_ago is not None:
        end = timezone.now().replace(microsecond=0) - ended_ago
        updates.update(current_period_start=end - timedelta(days=30), current_period_end=end)
    Subscription.objects.filter(pk=subscription.pk).update(**updates)
    subscription.refresh_from_db()
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=f"pay_l4_{workspace.pk.hex[:8]}",
        issued_at=subscription.current_period_start,
        period_start=subscription.current_period_start,
        period_end=subscription.current_period_end,
        amount_paid_paise=COMPLETE_MONTHLY,
    )
    fake.subscriptions[razorpay_id] = {
        "id": razorpay_id,
        "status": "active",
        "plan_id": "plan_test_complete_monthly",
        "paid_count": 1,
    }
    fake.invoices[razorpay_id] = []
    return subscription


def paid_invoice(fake, razorpay_id, payment_id, *, billing_start, amount=COMPLETE_MONTHLY):
    """Razorpay's paid invoice of one cycle, its payment captured, that no webhook told us."""
    fake.invoices.setdefault(razorpay_id, []).append(
        {
            "id": f"inv_{payment_id}",
            "status": "paid",
            "amount": amount,
            "amount_paid": amount,
            "payment_id": payment_id,
            "billing_start": ts(billing_start),
            "billing_end": ts(billing_start + timedelta(days=30)),
            "paid_at": ts(billing_start),
            "created_at": ts(billing_start),
        }
    )
    fake.payment_by_id[payment_id] = {
        "id": payment_id,
        "amount": amount,
        "status": "captured",
        "amount_refunded": 0,
    }


def retrying(client, workspace, fake):
    """A renewal that failed at the period end: pending with its grace."""
    subscription = legacy(workspace, fake, ended_ago=timedelta(hours=1))
    post_webhook(
        client,
        subscription_event("subscription.pending", subscription.razorpay_subscription_id),
        event_id=f"p_{workspace.pk.hex[:6]}",
    )
    row = subscription_row(workspace)
    assert row.status == "pending"
    return row


# --- H1: an old payment never pays a new period ----------------------------------------------


def test_an_old_unrecorded_payment_never_pays_a_new_period(fake_razorpay):
    """Before the fix the safety net took the newest unrecorded paid invoice, of any cycle."""
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay, ended_ago=timedelta(hours=3))
    sub_id = subscription.razorpay_subscription_id
    # A charge of the period that has just ended, whose webhook was lost.
    paid_invoice(
        fake_razorpay, sub_id, "pay_old_cycle", billing_start=subscription.current_period_start
    )
    fake_razorpay.subscriptions[sub_id].update(
        status="pending",
        current_start=ts(subscription.current_period_end),
        current_end=ts(subscription.current_period_end + timedelta(days=30)),
    )

    autopay.end_cancelled_autopay()

    row = subscription_row(workspace)
    assert row.status == "pending"
    assert row.current_period_end == subscription.current_period_end
    assert not Invoice.objects.filter(payment_id="pay_old_cycle").exists()


def test_a_payment_of_another_amount_never_pays_a_new_period(fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay, ended_ago=timedelta(hours=3))
    paid_invoice(
        fake_razorpay,
        subscription.razorpay_subscription_id,
        "pay_wrong_amount",
        billing_start=subscription.current_period_end,
        amount=100,
    )
    autopay.end_cancelled_autopay()
    assert subscription_row(workspace).status == "pending"


# --- M1: Razorpay is asked before a grace ends ------------------------------------------------


def test_a_paid_retry_whose_webhook_was_lost_is_recorded_at_grace_end(fake_razorpay, client):
    """Before the fix the grace end halted every pending row without asking Razorpay."""
    workspace, _ = new_business()
    row = retrying(client, workspace, fake_razorpay)
    period_end = row.current_period_end
    paid_invoice(
        fake_razorpay,
        row.razorpay_subscription_id,
        "pay_retry_lost",
        billing_start=period_end + timedelta(days=1),
    )

    autopay.end_cancelled_autopay(now=row.payment_grace_ends_at + timedelta(minutes=1))

    after = subscription_row(workspace)
    assert after.status == "active"
    assert after.payment_grace_ends_at is None
    assert after.current_period_start == period_end
    assert Invoice.objects.filter(payment_id="pay_retry_lost").count() == 1


def test_an_unpaid_retry_is_halted_at_grace_end(fake_razorpay, client):
    workspace, _ = new_business()
    row = retrying(client, workspace, fake_razorpay)
    autopay.end_cancelled_autopay(now=row.payment_grace_ends_at + timedelta(minutes=1))
    assert subscription_row(workspace).status == "halted"


def test_razorpay_unreachable_delays_the_halt_by_a_day_at_most(fake_razorpay, client):
    workspace, _ = new_business()
    row = retrying(client, workspace, fake_razorpay)
    deadline = row.payment_grace_ends_at
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)

    autopay.end_cancelled_autopay(now=deadline + timedelta(hours=1))
    assert subscription_row(workspace).status == "pending"

    autopay.end_cancelled_autopay(now=deadline + timedelta(hours=25))
    assert subscription_row(workspace).status == "halted"


# --- M2 / L3: plan changes --------------------------------------------------------------------


@pytest.fixture
def change(fake_razorpay):
    """A paid full-price plan cancelled at period end, with an approved annual change."""
    workspace, owner = new_business()
    session = start_plan(workspace)
    old_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.authenticate_subscription(old_id, status="active")
    fake_razorpay.subscriptions[old_id].update(
        paid_count=1, current_start=ts(now), current_end=ts(now + timedelta(days=30))
    )
    verify(api(owner, workspace), old_id)
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    new = start_plan(workspace, interval="annual")
    new_id = new["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id)
    autopay.confirm(checkout_for(new), fake_razorpay.subscriptions[new_id])
    return workspace, old_id, new_id, checkout_for(new).starts_at


def test_a_change_razorpay_doesnt_know_is_dropped(change, fake_razorpay):
    """Before the fix any fetch error kept the old plan for ever."""
    workspace, old_id, new_id, starts_at = change
    del fake_razorpay.subscriptions[new_id]
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))
    assert AutopayCheckout.objects.get(razorpay_subscription_id=new_id).status == "abandoned"
    fake_razorpay.subscriptions[old_id]["status"] = "cancelled"  # at its cycle end
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=2))
    assert subscription_row(workspace).status == "cancelled"


def test_an_unreachable_change_takes_over_unpaid_after_a_grace(change, fake_razorpay):
    workspace, _old_id, new_id, starts_at = change
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)

    autopay.end_cancelled_autopay(now=starts_at + timedelta(hours=1))
    assert subscription_row(workspace).razorpay_subscription_id != new_id

    autopay.end_cancelled_autopay(now=starts_at + GRACE + timedelta(minutes=1))
    row = subscription_row(workspace)
    assert (row.razorpay_subscription_id, row.status) == (new_id, "pending")
    autopay.end_cancelled_autopay(now=starts_at + GRACE + timedelta(hours=25))
    assert subscription_row(workspace).status == "halted"


def test_a_change_whose_first_charge_was_paid_late_is_recorded_at_grace_end(change, fake_razorpay):
    workspace, _old_id, new_id, starts_at = change
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))  # unpaid: grace
    assert subscription_row(workspace).status == "pending"
    paid_invoice(
        fake_razorpay,
        new_id,
        "pay_change_late",
        billing_start=starts_at,
        amount=checkout_for({"subscription_id": new_id}).recurring_charge_paise,
    )
    autopay.end_cancelled_autopay(now=starts_at + GRACE + timedelta(minutes=1))
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id) == ("active", new_id)


def test_a_change_is_dropped_when_the_workspace_moved_on(change, fake_razorpay):
    """Before the fix take_over replaced whatever plan the workspace had since paid for."""
    workspace, _old_id, new_id, starts_at = change
    Subscription.objects.filter(workspace=workspace).update(
        razorpay_subscription_id="sub_newer_paid_plan"
    )
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))
    assert AutopayCheckout.objects.get(razorpay_subscription_id=new_id).status == "abandoned"
    assert subscription_row(workspace).razorpay_subscription_id == "sub_newer_paid_plan"


def test_a_new_immediate_checkout_drops_waiting_changes(change, fake_razorpay):
    workspace, _old_id, new_id, _starts_at = change
    Subscription.objects.filter(workspace=workspace).update(status="expired")
    start_plan(workspace, plan="seller")
    assert AutopayCheckout.objects.get(razorpay_subscription_id=new_id).status == "abandoned"


# --- M3: "End access now" cancels at Razorpay -------------------------------------------------


def test_end_access_now_cancels_at_razorpay(fake_razorpay):
    """Before the fix the admin action only changed the row; Razorpay kept charging."""
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay)
    assert services.end_access_by_admin(subscription)
    row = subscription_row(workspace)
    assert row.status == "cancelled"
    assert row.razorpay_cancelled_at is not None
    assert fake_razorpay.subscriptions[row.razorpay_subscription_id]["status"] == "cancelled"


def test_a_failed_admin_cancel_is_retried(fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay)
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)
    services.end_access_by_admin(subscription)
    assert subscription_row(workspace).razorpay_cancelled_at is None
    fake_razorpay.fail_with = None
    tasks.reconcile_autopay_checkouts()
    assert subscription_row(workspace).razorpay_cancelled_at is not None


def test_a_charge_after_an_admin_end_is_refunded_not_restored(
    fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay)
    services.end_access_by_admin(subscription)
    sub_id = subscription.razorpay_subscription_id
    fake_razorpay.payment_by_id["pay_after_end"] = {
        "id": "pay_after_end",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }
    now = timezone.now()
    body = subscription_event(
        "subscription.charged",
        sub_id,
        plan_id="plan_test_complete_monthly",
        current_start=ts(now),
        current_end=ts(now + timedelta(days=30)),
        payment=charge_payment("pay_after_end", COMPLETE_MONTHLY, sub_id),
    )
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(client, body)

    assert subscription_row(workspace).status == "cancelled"
    assert StrayPayment.objects.get(payment_id="pay_after_end").refund_id
    assert not Invoice.objects.filter(payment_id="pay_after_end").exists()


# --- L4: deadlines ----------------------------------------------------------------------------


def test_a_stale_deadline_on_an_active_row_is_replaced(fake_razorpay, client):
    """Before the fix a deadline older code left on an active row was kept, so the next
    failure was halted at once."""
    workspace, _ = new_business()
    subscription = legacy(workspace, fake_razorpay, ended_ago=timedelta(hours=1))
    Subscription.objects.filter(pk=subscription.pk).update(
        payment_grace_ends_at=timezone.now() - timedelta(days=10)
    )
    post_webhook(
        client, subscription_event("subscription.pending", subscription.razorpay_subscription_id)
    )
    row = subscription_row(workspace)
    assert row.status == "pending"
    # A fresh grace from this failure, not the stale one.
    assert row.payment_grace_ends_at > timezone.now() + GRACE - timedelta(minutes=5)


def test_a_missing_deadline_is_set_from_now(fake_razorpay):
    """Like the 0017 backfill: a row found without a deadline gets now + the grace, not one
    built from a period end that may be long past."""
    workspace, _ = new_business()
    legacy(workspace, fake_razorpay, ended_ago=timedelta(days=10), status="pending")
    before = timezone.now()
    autopay.end_cancelled_autopay()
    row = subscription_row(workspace)
    assert row.status == "pending"
    assert row.payment_grace_ends_at >= before + GRACE
