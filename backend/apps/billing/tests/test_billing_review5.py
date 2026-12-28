"""Fifth review (L1, L2, L5, L6): each test failed before its fix, unless its docstring says it
guards behaviour that already held."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, services
from apps.billing.models import Invoice

from .helpers import charge_prices_without_gst, post_webhook, ts
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
    api,
    charge_payment,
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


# --- L5: a short month from Razorpay replaces our estimate of the paid period ---------------


def confirmed_on_our_estimate(fake, workspace, owner) -> str:
    """A full-price plan confirmed at Checkout's return before Razorpay sent its period: the
    period (and its invoice) is our estimate, one interval (30 days)."""
    sub_id = start_plan(workspace)["subscription_id"]
    fake.authenticate_subscription(sub_id, status="active", payment_id="pay_first")
    verify(api(owner, workspace), sub_id, "pay_first")
    row = subscription_row(workspace)
    assert row.status == "active"
    assert Invoice.objects.get(payment_id="pay_first").period_end == row.current_period_end
    return sub_id


def charged(fake, sub_id, payment_id, start, end, *, created_at=None):
    body = event_for(
        fake,
        "subscription.charged",
        sub_id,
        status="active",
        paid_count=1,
        current_start=ts(start),
        current_end=ts(end),
        payment=charge_payment(payment_id, COMPLETE_MONTHLY, sub_id),
    )
    if created_at is not None:
        body["created_at"] = ts(created_at)
    return body


@pytest.fixture
def february(fake_razorpay, client):
    """Confirmed on our estimate, then Razorpay's charge says the cycle is 28 days."""
    workspace, owner = new_business()
    sub_id = confirmed_on_our_estimate(fake_razorpay, workspace, owner)
    estimate = subscription_row(workspace).current_period_end
    start = timezone.now().replace(microsecond=0)
    end = start + timedelta(days=28)
    assert end < estimate - timedelta(hours=1)
    post_webhook(client, charged(fake_razorpay, sub_id, "pay_first", start, end), event_id="c1")
    return workspace, sub_id, start, end


def test_razorpays_shorter_cycle_replaces_our_estimate_for_the_same_payment(february):
    workspace, _sub_id, start, end = february
    row = subscription_row(workspace)
    invoice = Invoice.objects.get(payment_id="pay_first")
    # Before the fix the row kept our 30-day estimate while the invoice said 28 days.
    assert (row.current_period_start, row.current_period_end) == (start, end)
    assert (invoice.period_start, invoice.period_end) == (start, end)
    assert services.period_paid(row)
    assert Invoice.objects.filter(workspace=workspace).count() == 1


def test_a_bank_cancel_without_dates_in_a_short_month_keeps_the_paid_month(
    february, fake_razorpay, client
):
    workspace, sub_id, _start, end = february
    post_webhook(
        client,
        event_for(fake_razorpay, "subscription.cancelled", sub_id, status="cancelled"),
        event_id="x1",
    )
    row = subscription_row(workspace)
    # Before the fix: cancelled at once (the period didn't look paid).
    assert (row.status, row.cancel_at_period_end) == ("active", True)
    assert row.current_period_end == end

    # It ends at Razorpay's end, not at our longer estimate.
    fake_razorpay.subscriptions[sub_id]["status"] = "cancelled"
    autopay.end_cancelled_autopay(now=end + timedelta(minutes=1))
    assert subscription_row(workspace).status == "cancelled"


def test_a_failure_during_a_paid_short_month_is_ignored(february, fake_razorpay, client):
    workspace, sub_id, _start, _end = february
    failure = event_for(fake_razorpay, "subscription.pending", sub_id, status="pending")
    failure["created_at"] = ts(timezone.now() + timedelta(minutes=5))
    post_webhook(client, failure, event_id="p1")
    row = subscription_row(workspace)
    # Before the fix: a 4-day grace started on a paid month.
    assert (row.status, row.payment_grace_ends_at) == ("active", None)


def test_a_late_first_charge_never_shortens_the_period_a_renewal_bought(fake_razorpay, client):
    """Guard (held before): only the period of the very same payment is replaced."""
    workspace, owner = new_business()
    sub_id = confirmed_on_our_estimate(fake_razorpay, workspace, owner)
    start = timezone.now().replace(microsecond=0)
    renewal_start = start + timedelta(days=28)
    renewal_end = renewal_start + timedelta(days=31)
    post_webhook(
        client,
        charged(fake_razorpay, sub_id, "pay_second", renewal_start, renewal_end),
        event_id="c2",
    )
    # The first cycle's charge arrives last, with its 28 days.
    post_webhook(
        client,
        charged(fake_razorpay, sub_id, "pay_first", start, renewal_start),
        event_id="c1",
    )
    row = subscription_row(workspace)
    assert row.current_period_end == renewal_end
    first = Invoice.objects.get(payment_id="pay_first")
    assert (first.period_start, first.period_end) == (start, renewal_start)


def test_a_longer_cycle_from_razorpay_still_extends_our_estimate(fake_razorpay, client):
    """Guard (held before): Razorpay's longer cycle for the same payment is kept."""
    workspace, owner = new_business()
    sub_id = confirmed_on_our_estimate(fake_razorpay, workspace, owner)
    start = timezone.now().replace(microsecond=0)
    end = start + timedelta(days=31)
    post_webhook(client, charged(fake_razorpay, sub_id, "pay_first", start, end), event_id="c1")
    row = subscription_row(workspace)
    assert row.current_period_end == end
    assert services.period_paid(row)


def test_a_renewal_with_a_short_month_never_shortens_a_period_another_payment_bought(
    fake_razorpay, client
):
    """Guard (held before): a new payment whose dates end before the running period (clock
    or order differences) leaves the longer paid period alone."""
    workspace, owner = new_business()
    sub_id = confirmed_on_our_estimate(fake_razorpay, workspace, owner)
    before = subscription_row(workspace).current_period_end
    start = timezone.now().replace(microsecond=0)
    post_webhook(
        client,
        charged(fake_razorpay, sub_id, "pay_other", start, start + timedelta(days=28)),
        event_id="c3",
    )
    row = subscription_row(workspace)
    assert row.current_period_end == before
    assert row.status == "active"
