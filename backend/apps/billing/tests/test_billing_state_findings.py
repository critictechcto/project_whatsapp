"""Second security review (findings 1-3): each test failed before its fix."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay
from apps.billing.models import Invoice, Subscription

from .helpers import charge_prices_without_gst, make_active, post_webhook, subscription_event, ts
from .paid_trial_helpers import (
    api,
    buy_trial,
    charge_payment,
    checkout_for,
    event_for,
    new_business,
    start_plan,
    subscription_row,
    verify,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


# --- Finding 1: a pending event never gives a checkout in progress a grace ----------------------


def test_pending_on_a_checkout_of_a_halted_workspace_gives_no_access(fake_razorpay, client):
    workspace, _ = new_business()
    subscription = make_active(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status="halted", provider="razorpay")
    session = start_plan(workspace, plan="seller")  # a new checkout, never paid
    post_webhook(
        client,
        event_for(fake_razorpay, "subscription.pending", session["subscription_id"]),
    )
    row = subscription_row(workspace)
    assert (row.status, row.payment_grace_ends_at) == ("halted", None)


def test_pending_on_a_trial_checkout_doesnt_start_a_grace(fake_razorpay, client):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)  # trialing -> pending (checkout in progress)
    post_webhook(
        client,
        event_for(fake_razorpay, "subscription.pending", session["subscription_id"]),
    )
    assert subscription_row(workspace).payment_grace_ends_at is None
    # So the grace sweep never halts a trial.
    autopay.end_cancelled_autopay(now=timezone.now() + timedelta(days=5))
    assert subscription_row(workspace).status == "pending"


# --- Finding 2: a full-price confirm uses its own period, not the previous one ----------------


def test_full_price_after_a_halted_plan_gets_a_full_new_period(fake_razorpay):
    workspace, owner = new_business()
    subscription = make_active(workspace)  # period ends in 25 days, never renewed
    Subscription.objects.filter(pk=subscription.pk).update(status="halted", provider="razorpay")
    session = start_plan(workspace, plan="seller")
    sub_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(sub_id, status="active", payment_id="pay_new")

    before = timezone.now()
    verify(api(owner, workspace), sub_id, "pay_new")

    row = subscription_row(workspace)
    assert row.status == "active"
    assert row.current_period_start >= before
    assert row.current_period_end >= before + timedelta(days=30)
    invoice = Invoice.objects.get(payment_id="pay_new")
    assert invoice.period_end == row.current_period_end


def test_the_charged_event_corrects_the_invoice_period(fake_razorpay, client):
    workspace, owner = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(sub_id, status="active", payment_id="pay_new")
    verify(api(owner, workspace), sub_id, "pay_new")
    start = timezone.now().replace(microsecond=0) + timedelta(minutes=2)
    end = start + timedelta(days=31)
    post_webhook(
        client,
        event_for(
            fake_razorpay,
            "subscription.charged",
            sub_id,
            paid_count=1,
            current_start=ts(start),
            current_end=ts(end),
            payment=charge_payment("pay_new", 199_900, sub_id),
        ),
    )
    invoice = Invoice.objects.get(payment_id="pay_new")
    assert (invoice.period_start, invoice.period_end) == (start, end)
    assert subscription_row(workspace).current_period_end == end


# --- Finding 3: every move to active clears a stale grace -------------------------------------


def test_the_offer_grant_clears_a_stale_grace(fake_razorpay, client):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)
    stale = timezone.now() - timedelta(days=1)
    Subscription.objects.filter(workspace=workspace).update(payment_grace_ends_at=stale)
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])
    autopay.confirm(checkout_for(session), entity)
    assert subscription_row(workspace).payment_grace_ends_at is None

    # A later failed charge (the first full one, at the offer month's end) gets its full grace,
    # not the stale one.
    Subscription.objects.filter(workspace=workspace).update(
        current_period_end=timezone.now() - timedelta(minutes=30)
    )
    post_webhook(
        client,
        subscription_event("subscription.pending", session["subscription_id"]),
    )
    autopay.end_cancelled_autopay(now=timezone.now() + timedelta(hours=1))
    assert subscription_row(workspace).status == "pending"
