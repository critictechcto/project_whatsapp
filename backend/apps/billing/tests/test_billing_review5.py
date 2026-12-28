"""Fifth review (L1, L2, L5, L6): each test failed before its fix, unless its docstring says it
guards behaviour that already held."""

import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, services
from apps.billing.models import AutopayCheckout, Invoice, StrayPayment, Subscription

from .helpers import charge_prices_without_gst, make_active, post_webhook, ts
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
    api,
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


# --- L1: an older tab paid during a payment retry is refunded, never granted ---------------


@pytest.fixture
def retrying(fake_razorpay, client):
    """An activated plan whose renewal failed an hour ago: ``pending`` with its grace."""
    workspace, owner = new_business()
    old_id = f"sub_retry_{workspace.pk.hex[:8]}"
    subscription = make_active(workspace, razorpay_id=old_id)
    end = timezone.now() - timedelta(hours=1)
    Subscription.objects.filter(pk=subscription.pk).update(
        provider="razorpay", current_period_start=end - timedelta(days=30), current_period_end=end
    )
    subscription.refresh_from_db()
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=f"pay_p_{workspace.pk.hex[:8]}",
        issued_at=subscription.current_period_start,
        period_start=subscription.current_period_start,
        period_end=subscription.current_period_end,
        amount_paid_paise=COMPLETE_MONTHLY,
    )
    fake_razorpay.subscriptions[old_id] = {
        "id": old_id,
        "status": "pending",
        "plan_id": "plan_test_complete_monthly",
        "paid_count": 1,
    }
    fake_razorpay.invoices[old_id] = []
    post_webhook(client, event_for(fake_razorpay, "subscription.pending", old_id), event_id="p")
    row = subscription_row(workspace)
    assert row.status == "pending" and row.payment_grace_ends_at is not None
    return workspace, owner, old_id


def test_an_older_tab_paid_during_a_retry_is_refunded_not_granted(
    retrying, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, owner, old_id = retrying
    grace = subscription_row(workspace).payment_grace_ends_at
    first = start_plan(workspace, plan="seller")["subscription_id"]
    with django_capture_on_commit_callbacks(execute=True):
        second = start_plan(workspace, plan="marketer")["subscription_id"]

    # Before the fix the first tab stayed ``created`` (replacing the retrying plan) and was
    # granted when paid, on a mandate already cancelled at Razorpay.
    assert AutopayCheckout.objects.get(razorpay_subscription_id=first).status == "abandoned"
    assert fake_razorpay.subscriptions[first]["status"] == "cancelled"

    # The customer still completes the first tab (captured before our cancel reached Razorpay).
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_old_tab")
    with django_capture_on_commit_callbacks(execute=True):
        verify(api(owner, workspace), first, "pay_old_tab")
        post_webhook(
            client,
            event_for(
                fake_razorpay,
                "subscription.charged",
                first,
                status="active",
                paid_count=1,
                payment=charge_payment("pay_old_tab", 149_900, first),
            ),
            event_id="t1",
        )
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id) == ("pending", old_id)
    assert row.payment_grace_ends_at == grace
    assert not Invoice.objects.filter(payment_id="pay_old_tab").exists()
    assert StrayPayment.objects.get(payment_id="pay_old_tab").refund_id

    # The newest tab still replaces the retrying plan when paid.
    fake_razorpay.authenticate_subscription(second, status="active", payment_id="pay_new_tab")
    with django_capture_on_commit_callbacks(execute=True):
        verify(api(owner, workspace), second, "pay_new_tab")
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id, row.plan_id) == (
        "active",
        second,
        "marketer",
    )


def test_an_abandoned_older_tab_is_cancelled_again_until_razorpay_confirms(retrying, fake_razorpay):
    """The cancel of a dropped tab is retried by the reconcile task (before the fix a
    ``created`` tab with no problem was never retried)."""
    from apps.billing.razorpay import RazorpayError

    workspace, _owner, _old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    real_cancel = fake_razorpay.cancel_subscription

    def failing_cancel(subscription_id, *, at_cycle_end):
        if subscription_id == first:
            raise RazorpayError("down", status_code=503)
        return real_cancel(subscription_id, at_cycle_end=at_cycle_end)

    fake_razorpay.cancel_subscription = failing_cancel
    start_plan(workspace, plan="marketer")
    fake_razorpay.cancel_subscription = real_cancel
    assert fake_razorpay.subscriptions[first]["status"] == "created"

    autopay.reconcile()

    assert fake_razorpay.subscriptions[first]["status"] == "cancelled"
    assert AutopayCheckout.objects.get(razorpay_subscription_id=first).razorpay_cancelled_at


# --- L2: a plan change's first charge taken long before its start is invoiced once ---------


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
    return workspace, old_id, new_id, checkout_for(new)


def charge_change_early(fake, checkout, payment_id="pay_early"):
    """Razorpay takes the change's first charge now, long before its start."""
    new_id = checkout.razorpay_subscription_id
    amount = checkout.recurring_charge_paise
    starts_at = checkout.starts_at
    fake.subscriptions[new_id].update(
        status="active",
        paid_count=1,
        current_start=ts(starts_at),
        current_end=ts(starts_at + timedelta(days=365)),
    )
    fake.invoices[new_id] = [
        {
            "id": "inv_early",
            "entity": "invoice",
            "subscription_id": new_id,
            "status": "paid",
            "amount": amount,
            "amount_paid": amount,
            "payment_id": payment_id,
            "paid_at": ts(timezone.now()),
            "billing_start": ts(starts_at),
            "billing_end": ts(starts_at + timedelta(days=365)),
        }
    ]
    fake.payment_by_id[payment_id] = {
        "id": payment_id,
        "amount": amount,
        "status": "captured",
        "amount_refunded": 0,
    }
    return event_for(
        fake,
        "subscription.charged",
        new_id,
        paid_count=1,
        payment=charge_payment(payment_id, amount, new_id),
    )


def test_an_early_first_charge_of_a_change_is_invoiced_once_at_its_start(
    change, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, old_id, new_id, checkout = change
    starts_at = checkout.starts_at
    body = charge_change_early(fake_razorpay, checkout)

    with django_capture_on_commit_callbacks(execute=True):
        response = post_webhook(client, body, event_id="early")
    # Before the fix: ``unknown_subscription``, and the charge was never invoiced.
    assert response.json() == {"status": "logged"}
    assert not fake_razorpay.calls_to("refund_payment")
    assert subscription_row(workspace).razorpay_subscription_id == old_id
    assert not Invoice.objects.filter(payment_id="pay_early").exists()

    assert autopay.end_cancelled_autopay(now=starts_at + timedelta(minutes=1))["changed"] == 1
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id, row.interval) == ("active", new_id, "annual")
    assert row.current_period_start == starts_at
    invoice = Invoice.objects.get(payment_id="pay_early")
    assert (invoice.period_start, invoice.period_end) == (
        row.current_period_start,
        row.current_period_end,
    )
    assert invoice.total_paise == checkout.recurring_charge_paise
    assert services.period_paid(row)

    # Redelivered, and the task run again: still one invoice, nothing refunded.
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(client, body, event_id="early-again")
    autopay.end_cancelled_autopay(now=starts_at + timedelta(hours=1))
    assert Invoice.objects.filter(payment_id="pay_early").count() == 1
    assert not fake_razorpay.calls_to("refund_payment")
    assert subscription_row(workspace).status == "active"


def test_a_change_taken_over_by_its_activation_invoices_an_early_charge(
    change, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, _old_id, new_id, checkout = change
    body = charge_change_early(fake_razorpay, checkout)
    post_webhook(client, body, event_id="early")

    # Its start comes; Razorpay's activation arrives before the hourly task.
    starts_at = timezone.now().replace(microsecond=0) - timedelta(minutes=1)
    AutopayCheckout.objects.filter(pk=checkout.pk).update(starts_at=starts_at)
    fake_razorpay.subscriptions[new_id].update(
        current_start=ts(starts_at), current_end=ts(starts_at + timedelta(days=365))
    )
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(
            client,
            event_for(fake_razorpay, "subscription.activated", new_id, paid_count=1),
            event_id="act",
        )
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id) == ("active", new_id)
    # Before the fix it took over with no invoice for the charge.
    invoice = Invoice.objects.get(payment_id="pay_early")
    assert (invoice.period_start, invoice.period_end) == (
        row.current_period_start,
        row.current_period_end,
    )
    assert services.period_paid(row)


# --- L6: an active auto-pay row without a period end gets Razorpay's paid period -----------


def active_without_end(fake, workspace, **remote):
    razorpay_id = f"sub_noend_{workspace.pk.hex[:8]}"
    subscription = make_active(workspace, razorpay_id=razorpay_id)
    Subscription.objects.filter(pk=subscription.pk).update(
        provider="razorpay", current_period_end=None
    )
    fake.subscriptions[razorpay_id] = {
        "id": razorpay_id,
        "status": "active",
        "plan_id": "plan_test_complete_monthly",
        "paid_count": 1,
        **remote,
    }
    fake.invoices[razorpay_id] = []
    return razorpay_id


def test_a_missing_period_end_is_recorded_from_razorpays_paid_period(fake_razorpay):
    workspace, _ = new_business()
    start = timezone.now().replace(microsecond=0) - timedelta(days=3)
    end = start + timedelta(days=30)
    razorpay_id = active_without_end(
        fake_razorpay, workspace, current_start=ts(start), current_end=ts(end)
    )

    counts = autopay.end_cancelled_autopay()

    assert counts["period_recorded"] == 1
    row = subscription_row(workspace)
    # Before the fix the row kept no end, so no renewal check ever applied to it.
    assert (row.status, row.current_period_start, row.current_period_end) == ("active", start, end)
    assert autopay.end_cancelled_autopay()["period_recorded"] == 0

    # From now on the usual safety net covers it: nothing paid after its end starts the grace.
    fake_razorpay.subscriptions[razorpay_id]["status"] = "pending"
    autopay.end_cancelled_autopay(now=end + timedelta(hours=3))
    row = subscription_row(workspace)
    assert (row.status, row.payment_grace_ends_at is not None) == ("pending", True)


@pytest.mark.parametrize(
    "remote",
    [
        {"status": "halted"},
        {"status": "active", "paid_count": 0},
        {"status": "active"},  # no current_end
        {"status": "cancelled", "current_end": 1_700_000_000},  # ended in the past
    ],
    ids=["halted", "unpaid", "no-dates", "ended"],
)
def test_a_missing_period_end_never_ends_access(fake_razorpay, remote):
    """Guard: rows Razorpay shows no paid running period for are only logged, never ended
    (ending them needs the owner's approval first)."""
    workspace, _ = new_business()
    active_without_end(fake_razorpay, workspace, **remote)

    for hours in (0, 3, 24 * 40):
        counts = autopay.end_cancelled_autopay(now=timezone.now() + timedelta(hours=hours))
        assert counts["period_unknown"] == 1

    row = subscription_row(workspace)
    assert (row.status, row.current_period_end, row.payment_grace_ends_at) == (
        "active",
        None,
        None,
    )


def test_a_missing_period_end_is_left_alone_when_razorpay_cant_be_reached(fake_razorpay):
    """Guard: an unreachable Razorpay changes nothing."""
    from apps.billing.razorpay import RazorpayError

    workspace, _ = new_business()
    active_without_end(fake_razorpay, workspace, current_end=ts(timezone.now()))
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)
    autopay.end_cancelled_autopay()
    fake_razorpay.fail_with = None
    row = subscription_row(workspace)
    assert (row.status, row.current_period_end) == ("active", None)


# --- Review of L1-L6, item 1: a tab dropped while its payment is confirmed is refunded ----


def test_a_tab_dropped_while_its_charge_is_confirmed_is_refunded(
    retrying, fake_razorpay, client, monkeypatch, django_capture_on_commit_callbacks
):
    workspace, _owner, old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_racing")
    real_first_payment = autopay.first_payment

    def racing(checkout, charged_payment=None):
        payment = real_first_payment(checkout, charged_payment)
        start_plan(workspace, plan="marketer")  # a newer tab opens meanwhile
        return payment

    monkeypatch.setattr(autopay, "first_payment", racing)
    body = event_for(
        fake_razorpay,
        "subscription.charged",
        first,
        status="active",
        paid_count=1,
        payment=charge_payment("pay_racing", 149_900, first),
    )
    with django_capture_on_commit_callbacks(execute=True):
        response = post_webhook(client, body, event_id="race")

    # Before the fix: ``ignored``, and the payment stayed captured.
    assert response.json() == {"status": "refunding"}
    assert StrayPayment.objects.get(payment_id="pay_racing").refund_id
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id) == ("pending", old_id)


def test_a_dropped_tab_paid_with_no_webhook_is_refunded_at_checkouts_return(
    retrying, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, owner, old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    start_plan(workspace, plan="marketer")
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_verify_only")

    with django_capture_on_commit_callbacks(execute=True):
        verify(api(owner, workspace), first, "pay_verify_only")

    # Before the fix nothing recorded it: only a webhook could refund it.
    assert StrayPayment.objects.get(payment_id="pay_verify_only").refund_id
    assert subscription_row(workspace).razorpay_subscription_id == old_id


def test_a_tab_dropped_while_reconcile_confirms_it_is_refunded(
    retrying, fake_razorpay, monkeypatch
):
    workspace, _owner, old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    AutopayCheckout.objects.filter(razorpay_subscription_id=first).update(
        created_at=timezone.now() - timedelta(minutes=31)
    )
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_reconciled")
    real_first_payment = autopay.first_payment

    def racing(checkout, charged_payment=None):
        payment = real_first_payment(checkout, charged_payment)
        start_plan(workspace, plan="marketer")
        return payment

    monkeypatch.setattr(autopay, "first_payment", racing)
    autopay.reconcile()

    # Before the fix reconcile left it: the checkout is no longer ``created``.
    assert StrayPayment.objects.get(payment_id="pay_reconciled").refund_id
    assert subscription_row(workspace).razorpay_subscription_id == old_id


# --- Item 2: an early charge kept for a change is refunded if the change is dropped -------


def kept_early(change, fake, client):
    workspace, _old_id, _new_id, checkout = change
    response = post_webhook(client, charge_change_early(fake, checkout), event_id="early")
    assert response.json() == {"status": "logged"}
    checkout.refresh_from_db()
    # Before the fix the payment id wasn't kept anywhere.
    assert checkout.first_payment_id == "pay_early"
    return workspace, checkout


def test_cancelling_a_change_refunds_its_early_charge(
    change, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, checkout = kept_early(change, fake_razorpay, client)
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel_subscription(workspace=workspace, at_period_end=True)
    checkout.refresh_from_db()
    assert checkout.status == "abandoned"
    assert StrayPayment.objects.get(payment_id="pay_early").refund_id


def test_approving_another_change_refunds_the_first_changes_early_charge(
    change, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, _checkout = kept_early(change, fake_razorpay, client)
    other = start_plan(workspace, plan="seller")
    fake_razorpay.authenticate_subscription(other["subscription_id"])
    with django_capture_on_commit_callbacks(execute=True):
        autopay.confirm(checkout_for(other), fake_razorpay.subscriptions[other["subscription_id"]])
    # The customer would otherwise pay both changes for the same time.
    assert StrayPayment.objects.get(payment_id="pay_early").refund_id
    assert autopay.pending_change(workspace) == checkout_for(other)


@pytest.mark.parametrize("how", ["hourly_halted", "webhook_cancelled"])
def test_a_change_razorpay_ends_before_its_start_refunds_its_early_charge(
    change, fake_razorpay, client, django_capture_on_commit_callbacks, how
):
    _workspace, checkout = kept_early(change, fake_razorpay, client)
    new_id = checkout.razorpay_subscription_id
    with django_capture_on_commit_callbacks(execute=True):
        if how == "hourly_halted":
            fake_razorpay.subscriptions[new_id]["status"] = "halted"
            autopay.end_cancelled_autopay(now=checkout.starts_at + timedelta(minutes=1))
        else:
            post_webhook(
                client,
                event_for(fake_razorpay, "subscription.cancelled", new_id, status="cancelled"),
                event_id="cancelled",
            )
    checkout.refresh_from_db()
    assert checkout.status == "abandoned"
    assert StrayPayment.objects.get(payment_id="pay_early").refund_id
    assert not Invoice.objects.filter(payment_id="pay_early").exists()


# --- Item 4: a kept early charge is invoiced even when Razorpay's invoices can't be read ---


def test_a_kept_early_charge_is_invoiced_when_razorpays_invoices_are_unreadable(
    change, fake_razorpay, client
):
    from apps.billing.razorpay import RazorpayError

    workspace, checkout = kept_early(change, fake_razorpay, client)

    def unreadable(subscription_id):
        raise RazorpayError("down", status_code=503)

    fake_razorpay.fetch_subscription_invoices = unreadable
    starts_at = checkout.starts_at
    assert autopay.end_cancelled_autopay(now=starts_at + timedelta(hours=1))["deferred"] == 1
    assert autopay.end_cancelled_autopay(now=starts_at + timedelta(hours=25))["changed"] == 1

    row = subscription_row(workspace)
    assert row.status == "active"
    assert row.razorpay_subscription_id == checkout.razorpay_subscription_id
    # Before the fix it took over with no invoice, so the period never counted as paid.
    invoice = Invoice.objects.get(payment_id="pay_early")
    assert invoice.period_end == row.current_period_end
    assert services.period_paid(row)


# --- Item 3: a tab with a refund due isn't abandoned by a newer tab ------------------------


def test_a_newer_tab_leaves_a_tab_whose_refund_is_due(retrying):
    workspace, _owner, _old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    AutopayCheckout.objects.filter(razorpay_subscription_id=first).update(
        problem="Refund: superseded", first_payment_id="pay_due"
    )
    start_plan(workspace, plan="marketer")
    # Before the fix it was abandoned, so reconcile no longer retried its refund.
    assert AutopayCheckout.objects.get(razorpay_subscription_id=first).status == "created"


# --- Item 5: a row with no period end alerts once a day, not every hour --------------------


def test_a_missing_period_end_alerts_once_a_day(fake_razorpay, caplog):
    workspace, _ = new_business()
    active_without_end(fake_razorpay, workspace, status="halted")
    caplog.set_level(logging.WARNING, logger="apps.billing.autopay")

    autopay.end_cancelled_autopay()
    autopay.end_cancelled_autopay()

    levels = [r.levelno for r in caplog.records if "has no period end" in r.getMessage()]
    # Before the fix: an error on every run.
    assert levels == [logging.ERROR, logging.WARNING]


# --- Item 6: a charge on the old plan while a change waits is refunded ---------------------


def test_a_charge_on_the_old_plan_while_a_change_waits_is_refunded(
    change, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, old_id, _new_id, checkout = change
    before = subscription_row(workspace).current_period_end
    fake_razorpay.payment_by_id["pay_overlap"] = {
        "id": "pay_overlap",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }
    body = event_for(
        fake_razorpay,
        "subscription.charged",
        old_id,
        status="active",
        paid_count=2,
        current_start=ts(before),
        current_end=ts(before + timedelta(days=30)),
        payment=charge_payment("pay_overlap", COMPLETE_MONTHLY, old_id),
    )
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(client, body, event_id="overlap")

    row = subscription_row(workspace)
    # Before the fix the old plan ran on past the change's start and was invoiced again.
    assert row.current_period_end == before
    assert (row.status, row.cancel_at_period_end) == ("active", True)
    assert not Invoice.objects.filter(payment_id="pay_overlap").exists()
    assert StrayPayment.objects.get(payment_id="pay_overlap").refund_id
    assert fake_razorpay.subscriptions[old_id]["status"] == "cancelled"
    assert autopay.pending_change(workspace) == checkout


# --- Re-review A: a delayed charge for the running period isn't refunded as an overlap ------


def test_a_delayed_charge_for_the_running_period_is_kept_while_a_change_waits(
    fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, _owner = new_business()
    start = timezone.now().replace(microsecond=0) - timedelta(days=3)
    end = start + timedelta(days=30)
    razorpay_id = active_without_end(
        fake_razorpay, workspace, current_start=ts(start), current_end=ts(end)
    )
    autopay.end_cancelled_autopay()  # L6 records Razorpay's period; no invoice for it
    assert not Invoice.objects.filter(workspace=workspace).exists()
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    change = start_plan(workspace, interval="annual")
    change_id = change["subscription_id"]
    fake_razorpay.authenticate_subscription(change_id)
    autopay.confirm(checkout_for(change), fake_razorpay.subscriptions[change_id])
    assert autopay.pending_change(workspace) == checkout_for(change)

    # The charge that bought the running period arrives late.
    fake_razorpay.payment_by_id["pay_bought"] = {
        "id": "pay_bought",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }
    body = event_for(
        fake_razorpay,
        "subscription.charged",
        razorpay_id,
        status="active",
        paid_count=1,
        current_start=ts(start),
        current_end=ts(end),
        payment=charge_payment("pay_bought", COMPLETE_MONTHLY, razorpay_id),
    )
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(client, body, event_id="late")

    # Before the fix it was refunded as if it paid for the change's time.
    assert not StrayPayment.objects.filter(payment_id="pay_bought").exists()
    invoice = Invoice.objects.get(payment_id="pay_bought")
    assert (invoice.period_start, invoice.period_end) == (start, end)
    row = subscription_row(workspace)
    assert (row.status, row.cancel_at_period_end, row.current_period_end) == ("active", True, end)
    assert services.period_paid(row)
    assert autopay.pending_change(workspace) == checkout_for(change)


# --- Re-review (a): an abandoned tab paid with no webhook is refunded once cancelled -------


def test_a_paid_tab_dropped_by_a_newer_tab_is_refunded_when_its_cancel_is_confirmed(
    retrying, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, _owner, _old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    # Paid; its webhook is lost and the customer never returns to Checkout.
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_silent")

    with django_capture_on_commit_callbacks(execute=True):
        start_plan(workspace, plan="marketer")

    # Before the fix nothing ever looked at it again.
    assert StrayPayment.objects.get(payment_id="pay_silent").refund_id
    autopay.reconcile()
    refunds = fake_razorpay.calls_to("refund_payment")
    assert [c["payment_id"] for c in refunds].count("pay_silent") == 1


def test_a_paid_tab_whose_cancel_failed_is_refunded_when_reconcile_cancels_it(
    retrying, fake_razorpay
):
    from apps.billing.razorpay import RazorpayError

    workspace, _owner, _old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_silent")
    real_cancel = fake_razorpay.cancel_subscription

    def failing_cancel(subscription_id, *, at_cycle_end):
        if subscription_id == first:
            raise RazorpayError("down", status_code=503)
        return real_cancel(subscription_id, at_cycle_end=at_cycle_end)

    fake_razorpay.cancel_subscription = failing_cancel
    start_plan(workspace, plan="marketer")
    fake_razorpay.cancel_subscription = real_cancel
    assert not StrayPayment.objects.filter(payment_id="pay_silent").exists()

    autopay.reconcile()

    assert StrayPayment.objects.get(payment_id="pay_silent").refund_id
    assert AutopayCheckout.objects.get(razorpay_subscription_id=first).razorpay_cancelled_at


def test_a_cancelled_tab_is_checked_again_when_its_payments_cant_be_read(
    retrying, fake_razorpay, monkeypatch
):
    from apps.billing.razorpay import RazorpayError

    workspace, _owner, _old_id = retrying
    first = start_plan(workspace, plan="seller")["subscription_id"]
    fake_razorpay.authenticate_subscription(first, status="active", payment_id="pay_silent")

    def unreadable(subscription_id):
        raise RazorpayError("down", status_code=503)

    monkeypatch.setattr(fake_razorpay, "fetch_subscription_invoices", unreadable)
    start_plan(workspace, plan="marketer")
    tab = AutopayCheckout.objects.get(razorpay_subscription_id=first)
    # Unchecked: its cancel is marked unconfirmed again, so reconcile repeats both.
    assert (tab.status, tab.razorpay_cancelled_at) == ("abandoned", None)
    assert not StrayPayment.objects.filter(payment_id="pay_silent").exists()

    monkeypatch.undo()
    autopay.reconcile()

    assert StrayPayment.objects.get(payment_id="pay_silent").refund_id
    assert AutopayCheckout.objects.get(razorpay_subscription_id=first).razorpay_cancelled_at
