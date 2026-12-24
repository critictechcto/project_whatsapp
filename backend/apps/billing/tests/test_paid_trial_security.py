"""Security review of the paid-trial billing: access is granted or kept only with a captured
payment (or a short, fixed grace while Razorpay retries), and paying customers are never cut
off by late or out-of-order webhooks."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, services
from apps.billing.models import AutopayCheckout, Invoice, Subscription

from .helpers import (
    charge_prices_without_gst,
    make_active,
    post_webhook,
    subscription_event,
    ts,
)
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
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

GRACE = getattr(services, "PAYMENT_GRACE", timedelta(days=4))


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


def paid_invoice(subscription, payment_id="pay_period1"):
    """The invoice of a captured charge covering the subscription's current period."""
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment_id,
        issued_at=subscription.current_period_start,
        period_start=subscription.current_period_start,
        period_end=subscription.current_period_end,
        amount_paid_paise=COMPLETE_MONTHLY,
    )


def legacy_active(workspace, *, renewal_due: bool = False):
    """An activated auto-pay plan; with ``renewal_due`` its period has just ended (a renewal
    charge is due, which is when Razorpay reports a failure)."""
    subscription = make_active(workspace)
    fields = {"provider": "razorpay"}
    if renewal_due:
        end = timezone.now() - timedelta(minutes=30)
        fields.update(current_period_start=end - timedelta(days=30), current_period_end=end)
    Subscription.objects.filter(pk=subscription.pk).update(**fields)
    subscription.refresh_from_db()
    return subscription


# --- Finding 1: "paid ahead" needs a payment for the current period ---------------------------


def test_an_unpaid_period_ends_when_razorpay_cancels(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace)
    body = subscription_event(
        "subscription.cancelled",
        subscription.razorpay_subscription_id,
        status="cancelled",
        current_end=ts(subscription.current_period_end),
    )
    post_webhook(client, body)
    assert subscription_row(workspace).status == "cancelled"


def test_an_unpaid_period_is_halted_by_a_later_halted_event(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(cancel_at_period_end=True)
    body = subscription_event("subscription.halted", subscription.razorpay_subscription_id)
    post_webhook(client, body)
    assert subscription_row(workspace).status == "halted"


def test_a_paid_period_survives_a_late_cancel_and_halted_webhook(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace)
    paid_invoice(subscription)
    sub_id = subscription.razorpay_subscription_id
    post_webhook(
        client,
        subscription_event(
            "subscription.cancelled", sub_id, current_end=ts(subscription.current_period_end)
        ),
        event_id="e1",
    )
    post_webhook(client, subscription_event("subscription.halted", sub_id), event_id="e2")
    row = subscription_row(workspace)
    assert (row.status, row.cancel_at_period_end) == ("active", True)


# --- Finding 2: a plan change takes over fully only with a captured first charge --------------


@pytest.fixture
def change_due(fake_razorpay):
    """A full-price auto-pay plan cancelled at period end, with an approved annual change that
    starts at its end. Returns ``(workspace, owner, new_id, starts_at)``."""
    workspace, owner = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.authenticate_subscription(sub_id, status="active")
    fake_razorpay.subscriptions[sub_id].update(
        paid_count=1, current_start=ts(now), current_end=ts(now + timedelta(days=30))
    )
    verify(api(owner, workspace), sub_id)
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    change = start_plan(workspace, interval="annual")
    new_id = change["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id)  # approved; nothing charged yet
    autopay.confirm(checkout_for(change), fake_razorpay.subscriptions[new_id])
    return workspace, owner, new_id, checkout_for(change).starts_at


def test_a_change_whose_first_charge_hasnt_happened_gets_only_a_short_grace(
    change_due, fake_razorpay
):
    workspace, _, new_id, starts_at = change_due
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))
    row = subscription_row(workspace)
    assert row.razorpay_subscription_id == new_id
    assert row.status == "pending"
    assert row.current_period_end <= starts_at + GRACE
    # Not charged by the end of the grace: restricted.
    autopay.end_cancelled_autopay(now=starts_at + GRACE + timedelta(minutes=1))
    assert subscription_row(workspace).status == "halted"


def test_a_halted_or_cancelled_change_is_dropped(change_due, fake_razorpay):
    workspace, _, new_id, starts_at = change_due
    old_id = subscription_row(workspace).razorpay_subscription_id
    fake_razorpay.subscriptions[old_id]["status"] = "cancelled"  # at its cycle end
    fake_razorpay.subscriptions[new_id]["status"] = "halted"
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))
    assert AutopayCheckout.objects.get(razorpay_subscription_id=new_id).status == "abandoned"
    assert subscription_row(workspace).razorpay_subscription_id != new_id
    assert subscription_row(workspace).status == "cancelled"


def test_halted_for_a_due_change_is_not_ignored(change_due, fake_razorpay, client):
    import time_machine

    workspace, _, new_id, starts_at = change_due
    with time_machine.travel(starts_at + timedelta(hours=2)):
        post_webhook(client, event_for(fake_razorpay, "subscription.halted", new_id, paid_count=0))
    row = subscription_row(workspace)
    assert (row.razorpay_subscription_id, row.status) == (new_id, "halted")


def test_a_paid_change_takes_over_with_its_full_period_in_any_order(
    change_due, fake_razorpay, client
):
    workspace, _, new_id, starts_at = change_due
    fake_razorpay.subscriptions[new_id].update(
        status="active",
        paid_count=1,
        current_start=ts(starts_at),
        current_end=ts(starts_at + timedelta(days=365)),
    )
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        new_id,
        paid_count=1,
        payment=charge_payment("pay_annual", 1_999_000, new_id),
    )
    activated = event_for(fake_razorpay, "subscription.activated", new_id, paid_count=1)
    # Charged first, activated late, then the hourly task: full period, kept.
    post_webhook(client, charged, event_id="c1")
    post_webhook(client, activated, event_id="a1")
    autopay.end_cancelled_autopay(now=starts_at + timedelta(days=10))
    row = subscription_row(workspace)
    assert (row.status, row.interval) == ("active", "annual")
    assert row.current_period_end == starts_at + timedelta(days=365)


def test_the_hourly_task_takes_over_a_paid_change_when_its_webhooks_are_late(
    change_due, fake_razorpay
):
    workspace, _, new_id, starts_at = change_due
    fake_razorpay.subscriptions[new_id].update(
        status="active",
        paid_count=1,
        current_start=ts(starts_at),
        current_end=ts(starts_at + timedelta(days=365)),
    )
    autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))
    row = subscription_row(workspace)
    assert row.status == "active"
    assert row.current_period_end == starts_at + timedelta(days=365)


# --- Finding 3: a new checkout can't extend a payment retry -----------------------------------


def test_a_new_checkout_doesnt_extend_a_failed_renewal(client, fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy_active(workspace, renewal_due=True)
    post_webhook(
        client, subscription_event("subscription.pending", subscription.razorpay_subscription_id)
    )
    assert subscription_row(workspace).status == "pending"
    start_plan(workspace, plan="seller")
    start_plan(workspace, plan="marketer")

    autopay.end_cancelled_autopay(now=timezone.now() + GRACE + timedelta(hours=1))

    assert subscription_row(workspace).status == "halted"


def test_a_retry_that_succeeds_keeps_the_plan(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace, renewal_due=True)
    sub_id = subscription.razorpay_subscription_id
    post_webhook(client, subscription_event("subscription.pending", sub_id), event_id="p1")
    now = timezone.now()
    post_webhook(
        client,
        subscription_event(
            "subscription.charged",
            sub_id,
            plan_id="plan_test_complete_monthly",
            current_start=ts(now),
            current_end=ts(now + timedelta(days=30)),
            payment=charge_payment("pay_retry", COMPLETE_MONTHLY, sub_id),
        ),
        event_id="c1",
    )
    autopay.end_cancelled_autopay(now=now + GRACE + timedelta(hours=1))
    assert subscription_row(workspace).status == "active"


def test_a_late_successful_retry_restores_a_halted_plan(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace, renewal_due=True)
    sub_id = subscription.razorpay_subscription_id
    post_webhook(client, subscription_event("subscription.pending", sub_id), event_id="p1")
    autopay.end_cancelled_autopay(now=timezone.now() + GRACE + timedelta(hours=1))
    assert subscription_row(workspace).status == "halted"
    now = timezone.now()
    post_webhook(
        client,
        subscription_event(
            "subscription.charged",
            sub_id,
            plan_id="plan_test_complete_monthly",
            current_start=ts(now),
            current_end=ts(now + timedelta(days=30)),
            payment=charge_payment("pay_late_retry", COMPLETE_MONTHLY, sub_id),
        ),
        event_id="c1",
    )
    assert subscription_row(workspace).status == "active"


# --- Own review: full price, charged, legacy rows ---------------------------------------------


def test_full_price_approval_without_a_charge_doesnt_grant(fake_razorpay, client):
    workspace, owner = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(sub_id, paid=False)

    post_webhook(client, event_for(fake_razorpay, "subscription.authenticated", sub_id))
    body = verify(api(owner, workspace), sub_id).json()

    assert body["status"] == "awaiting_payment"
    assert body["can_send"] is False


@pytest.mark.parametrize("order", ["charged_first", "authenticated_first"])
def test_full_price_is_granted_once_charged_in_any_order(fake_razorpay, client, order):
    workspace, _ = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.authenticate_subscription(sub_id, status="active", payment_id="pay_first")
    fake_razorpay.subscriptions[sub_id].update(
        paid_count=1, current_start=ts(now), current_end=ts(now + timedelta(days=30))
    )
    events = [
        ("a1", event_for(fake_razorpay, "subscription.authenticated", sub_id, paid_count=0)),
        (
            "c1",
            event_for(
                fake_razorpay,
                "subscription.charged",
                sub_id,
                paid_count=1,
                payment=charge_payment("pay_first", COMPLETE_MONTHLY, sub_id),
            ),
        ),
    ]
    if order == "charged_first":
        events.reverse()
    for event_id, body in events:
        post_webhook(client, body, event_id=event_id)
    row = subscription_row(workspace)
    assert row.status == "active"
    assert Invoice.objects.filter(payment_id="pay_first").count() == 1


def test_a_charge_that_wasnt_captured_doesnt_extend_the_period(client):
    workspace, _ = new_business()
    subscription = legacy_active(workspace)
    before = subscription.current_period_end
    payment = charge_payment("pay_failed", COMPLETE_MONTHLY, subscription.razorpay_subscription_id)
    payment["status"] = "failed"
    post_webhook(
        client,
        subscription_event(
            "subscription.charged",
            subscription.razorpay_subscription_id,
            plan_id="plan_test_complete_monthly",
            current_start=ts(before),
            current_end=ts(before + timedelta(days=30)),
            payment=payment,
        ),
    )
    assert subscription_row(workspace).current_period_end == before
    assert not Invoice.objects.filter(payment_id="pay_failed").exists()


def test_a_legacy_checkout_isnt_granted_by_an_unpaid_authenticated_event(client):
    workspace, _ = new_business()
    # A checkout opened before checkouts were recorded (no AutopayCheckout row).
    services.get_subscription(workspace)
    Subscription.objects.filter(workspace=workspace).update(
        status="pending", razorpay_subscription_id="sub_legacy_open"
    )
    body = subscription_event(
        "subscription.authenticated",
        "sub_legacy_open",
        plan_id="plan_test_complete_monthly",
        status="authenticated",
    )
    body["payload"]["subscription"]["entity"]["paid_count"] = 0
    post_webhook(client, body)
    assert subscription_row(workspace).status == "pending"


def test_a_paid_trial_purchase_is_unaffected(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    assert subscription_row(workspace).status == "trialing"
