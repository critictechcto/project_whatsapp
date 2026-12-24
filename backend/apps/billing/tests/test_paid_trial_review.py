"""Fixes from the paid-trial review (H1, M1-M5, L1-L3): each test failed before its fix."""

from datetime import timedelta

import pytest
from django.contrib.admin.sites import site
from django.core import mail
from django.test import RequestFactory
from django.utils import timezone

from apps.billing import autopay, services, tasks, trial
from apps.billing.models import AutopayCheckout, BillingOrder, Subscription, TrialPurchase
from apps.billing.razorpay import RazorpayError
from apps.tenants.factories import MembershipFactory, WorkspaceFactory
from apps.whatsapp.factories import PhoneNumberFactory

from .helpers import charge_prices_without_gst, post_webhook
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
    HALF_COMPLETE,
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


@pytest.fixture
def trialing(fake_razorpay):
    workspace, owner = new_business()
    buy_trial(workspace, fake_razorpay)
    return workspace, owner


def backdate(checkout, **delta):
    AutopayCheckout.objects.filter(pk=checkout.pk).update(
        created_at=timezone.now() - timedelta(**delta)
    )


# --- H1: a workspace that never paid never leaves awaiting_payment by a cancel ----------------


def test_cancel_racing_a_new_checkout_keeps_awaiting_payment(fake_razorpay, monkeypatch):
    workspace, _ = new_business()
    start_plan(workspace)
    real_cancel = services._cancel_quietly

    def cancel_while_a_new_checkout_starts(razorpay_id):
        real_cancel(razorpay_id)
        Subscription.objects.filter(workspace=workspace).update(
            razorpay_subscription_id="sub_newer_tab"
        )

    monkeypatch.setattr(services, "_cancel_quietly", cancel_while_a_new_checkout_starts)

    subscription = services.cancel_subscription(workspace=workspace, at_period_end=False)

    assert subscription.status == "awaiting_payment"
    assert subscription.razorpay_subscription_id == "sub_newer_tab"


def test_cancel_of_an_awaiting_checkout_only_forgets_it(fake_razorpay):
    workspace, _ = new_business()
    start_plan(workspace)
    subscription = services.cancel_subscription(workspace=workspace, at_period_end=False)
    assert (subscription.status, subscription.razorpay_subscription_id) == (
        "awaiting_payment",
        None,
    )


@pytest.mark.parametrize(
    "event", ["subscription.pending", "subscription.halted", "subscription.cancelled"]
)
def test_webhooks_leave_awaiting_payment_alone(fake_razorpay, client, event):
    workspace, _ = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    # A row that awaits payment yet has an activated (old) Razorpay subscription id.
    Subscription.objects.filter(workspace=workspace).update(activated_at=timezone.now())
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).delete()

    post_webhook(client, event_for(fake_razorpay, event, sub_id, status="cancelled"))

    assert subscription_row(workspace).status == "awaiting_payment"


# --- M1: a payment still being approved isn't refunded; old checkouts aren't reused -----------


def test_a_recent_captured_payment_waits_for_the_mandate(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    fake_razorpay.authenticate_subscription(
        session["subscription_id"], status="created", paid=False, payment_id="pay_upi"
    )
    checkout = checkout_for(session)
    backdate(checkout, minutes=45)

    assert tasks.reconcile_autopay_checkouts()["refunded"] == 0
    assert checkout_for(session).status == "created"
    assert not fake_razorpay.calls_to("refund_payment")

    # The mandate registers late: it is confirmed, never refunded.
    fake_razorpay.subscriptions[session["subscription_id"]]["status"] = "authenticated"
    fake_razorpay.invoices[session["subscription_id"]][0].update(
        status="paid", amount_paid=HALF_COMPLETE
    )
    assert tasks.reconcile_autopay_checkouts()["confirmed"] == 1
    assert not fake_razorpay.calls_to("refund_payment")


def test_an_hour_old_payment_without_a_mandate_is_refunded(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    fake_razorpay.authenticate_subscription(
        session["subscription_id"], status="created", paid=False, payment_id="pay_upi"
    )
    backdate(checkout_for(session), minutes=45)
    fake_razorpay.payment_by_id["pay_upi"]["created_at"] -= 61 * 60
    assert tasks.reconcile_autopay_checkouts()["refunded"] == 1


def test_checkouts_older_than_20_minutes_are_not_reused(trialing, fake_razorpay):
    workspace, _ = trialing
    first = start_plan(workspace)
    backdate(checkout_for(first), minutes=21)

    second = start_plan(workspace)

    assert second["subscription_id"] != first["subscription_id"]
    assert fake_razorpay.subscriptions[first["subscription_id"]]["status"] == "cancelled"
    assert checkout_for(first).razorpay_cancelled_at is not None


# --- M2: an early cancelled webhook doesn't end a paid period ----------------------------------


@pytest.fixture
def in_offer_month(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])
    autopay.confirm(checkout_for(session), entity)
    return workspace, owner, session["subscription_id"]


def test_cancelled_webhook_before_our_cancel_is_saved_keeps_the_offer_month(
    in_offer_month, fake_razorpay, client
):
    workspace, _, sub_id = in_offer_month
    # The webhook is processed before cancel_subscription saves cancel_at_period_end (or the
    # bank revoked the mandate): either way the paid month runs to its end.
    fake_razorpay.subscriptions[sub_id]["status"] = "cancelled"
    post_webhook(client, event_for(fake_razorpay, "subscription.cancelled", sub_id))

    subscription = subscription_row(workspace)
    assert (subscription.status, subscription.cancel_at_period_end) == ("active", True)
    end = subscription.current_period_end
    assert autopay.end_cancelled_autopay(now=end + timedelta(minutes=1))["cancelled"] == 1
    assert subscription_row(workspace).status == "cancelled"


# --- M3: checkouts we gave up on are cancelled, and charges on them refunded -------------------


def test_a_mismatch_cancels_the_mandate_at_once(
    trialing, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, owner = trialing
    session = start_plan(workspace)
    fake_razorpay.authenticate_subscription(session["subscription_id"], amount=HALF_COMPLETE + 1)

    with django_capture_on_commit_callbacks(execute=True):
        verify(api(owner, workspace), session["subscription_id"])

    checkout = checkout_for(session)
    assert checkout.problem.startswith("Mismatch:")
    assert checkout.razorpay_cancelled_at is not None
    assert fake_razorpay.subscriptions[session["subscription_id"]]["status"] == "cancelled"


def test_a_charge_on_an_abandoned_checkout_is_cancelled_and_refunded(
    trialing, fake_razorpay, client, django_capture_on_commit_callbacks
):
    workspace, _ = trialing
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).update(status="abandoned")
    fake_razorpay.subscriptions[sub_id]["status"] = "active"
    fake_razorpay.payment_by_id["pay_stray"] = {
        "id": "pay_stray",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        sub_id,
        payment=charge_payment("pay_stray", COMPLETE_MONTHLY, sub_id),
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = post_webhook(client, charged)
    with django_capture_on_commit_callbacks(execute=True):
        again = post_webhook(client, charged, event_id="evt_again")

    assert response.json() == {"status": "refunding"}
    assert again.json() == {"status": "refunding"}
    assert fake_razorpay.subscriptions[sub_id]["status"] == "cancelled"
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert (refund["payment_id"], refund["amount"]) == ("pay_stray", COMPLETE_MONTHLY)
    assert subscription_row(workspace).status != "active"


def test_a_failed_cancel_is_retried_until_razorpay_confirms(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).update(status="abandoned")
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)
    assert autopay.cancel_at_razorpay(sub_id) is False
    assert checkout_for(session).razorpay_cancelled_at is None

    fake_razorpay.fail_with = None
    assert tasks.reconcile_autopay_checkouts()["cancelled"] == 1
    assert checkout_for(session).razorpay_cancelled_at is not None
    assert tasks.reconcile_autopay_checkouts()["cancelled"] == 0


def test_the_live_subscription_is_never_cancelled_by_the_sweep(in_offer_month, fake_razorpay):
    _workspace, _, sub_id = in_offer_month
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).update(problem="Mismatch: x")
    assert not autopay.giving_up_not_cancelled().exists()
    assert fake_razorpay.subscriptions[sub_id]["status"] == "authenticated"


def test_admin_lists_checkouts_that_need_attention(trialing, fake_razorpay, admin_user):
    from apps.billing.admin import NeedsAttentionFilter

    workspace, _ = trialing
    fine = checkout_for(start_plan(workspace))
    problem = checkout_for(start_plan(workspace, plan="seller"))
    AutopayCheckout.objects.filter(pk=problem.pk).update(problem="Mismatch: x")
    request = RequestFactory().get("/", {"attention": "problem"})
    request.user = admin_user
    model_admin = site._registry[AutopayCheckout]
    listed = NeedsAttentionFilter(
        request, {"attention": ["problem"]}, AutopayCheckout, model_admin
    ).queryset(request, AutopayCheckout.objects.all())
    assert list(listed) == [problem]
    assert fine not in listed


# --- M4: once per business holds at payment time ----------------------------------------------


def test_same_owner_paying_two_workspaces_gets_one_trial_and_one_refund(
    fake_razorpay, django_capture_on_commit_callbacks
):
    first, owner = new_business()
    second = WorkspaceFactory(created_by=owner)
    MembershipFactory(workspace=second, user=owner, role="owner")
    from apps.billing.models import BillingProfile

    from .helpers import MAHARASHTRA_PROFILE

    BillingProfile.objects.create(workspace=second, **MAHARASHTRA_PROFILE)
    order_one = trial.start_trial_checkout(workspace=first)["order_id"]
    order_two = trial.start_trial_checkout(workspace=second)["order_id"]
    fake_razorpay.pay_order(order_one, payment_id="pay_w1")
    fake_razorpay.pay_order(order_two, payment_id="pay_w2")

    services.fulfil_order(order_one, payment_id="pay_w1")
    with django_capture_on_commit_callbacks(execute=True):
        services.fulfil_order(order_two, payment_id="pay_w2")

    assert TrialPurchase.objects.count() == 1
    assert subscription_row(second).status == "awaiting_payment"
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert refund["payment_id"] == "pay_w2"
    assert BillingOrder.objects.get(order_id=order_two).refund_id


# --- M5: numbers connected after the trial are checked for the offer ---------------------------


def test_a_number_of_another_business_trial_removes_the_offer(trialing, fake_razorpay):
    other, _ = new_business("Other")
    PhoneNumberFactory(waba__workspace=other, display_phone_number="+91 90000 33333")
    buy_trial(other, fake_razorpay, payment_id="pay_other")
    workspace, owner = trialing
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 90000 33333")

    plans = api(owner, workspace).get("/api/v1/billing/plans/").json()
    body = api(owner, workspace).get("/api/v1/billing/subscription/").json()

    assert all(plan["first_month_offer"] is None for plan in plans)
    assert body["trial_offer"]["offer"] is None
    assert start_plan(workspace)["terms"]["discount_percent"] is None


def test_a_number_connected_after_the_offer_checkout_is_honoured_and_flagged(
    trialing, fake_razorpay
):
    """Decision (lead, review 3): the customer saw and paid the half-price month, so it is
    granted; the checkout is flagged for the owner, nothing is refunded."""
    other, _ = new_business("Other")
    PhoneNumberFactory(waba__workspace=other, display_phone_number="+91 90000 44444")
    buy_trial(other, fake_razorpay, payment_id="pay_other")
    workspace, _owner = trialing
    session = start_plan(workspace)
    assert session["terms"]["discount_percent"] == 50
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 90000 44444")
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])

    assert autopay.confirm(checkout_for(session), entity) == "confirmed"

    checkout = checkout_for(session)
    assert checkout.status == "authenticated"
    assert checkout.problem.startswith("Needs attention")
    assert not fake_razorpay.calls_to("refund_payment")
    assert TrialPurchase.objects.get(workspace=workspace).offer_used_at is not None
    assert subscription_row(workspace).status == "active"


def test_numbers_are_added_to_the_purchase_at_offer_time(trialing, fake_razorpay):
    workspace, _ = trialing
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 90000 55555")
    start_plan(workspace)
    assert TrialPurchase.objects.get(workspace=workspace).whatsapp_numbers == ["+919000055555"]


# --- L2 ----------------------------------------------------------------------------------------


def test_a_duplicate_trial_without_a_razorpay_payment_id_is_left_for_a_manual_refund(
    fake_razorpay, caplog
):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    order = BillingOrder.objects.create(
        workspace=workspace,
        kind="trial",
        provider="razorpay",
        order_id="order_nopay",
        plan_id="complete",
        interval="monthly",
        amount_paise=9900,
        trial_price_paise=9900,
        trial_days=10,
        trial_discount_percent=50,
        trial_offer_days_after_trial=7,
    )
    services.fulfil_order("order_nopay", payment_id="order_nopay")
    BillingOrder.objects.filter(pk=order.pk).update(
        updated_at=timezone.now() - timedelta(minutes=20)
    )

    assert trial.refund_trial_order(order.pk) is False
    assert "must be refunded by hand" in caplog.text
    assert tasks.reconcile_autopay_checkouts()["trial_refunds"] == 0
    assert not fake_razorpay.calls_to("fetch_payment")


def test_one_bad_row_doesnt_stop_reconcile(trialing, fake_razorpay, monkeypatch):
    workspace, _ = trialing
    broken = start_plan(workspace, plan="seller")
    good = start_plan(workspace)
    for session in (broken, good):
        fake_razorpay.authenticate_subscription(session["subscription_id"])
        backdate(checkout_for(session), minutes=40)
    real_confirm = autopay.confirm

    def confirm(checkout, entity, **kwargs):
        if checkout.razorpay_subscription_id == broken["subscription_id"]:
            raise ValueError("a bad row")
        return real_confirm(checkout, entity, **kwargs)

    monkeypatch.setattr(autopay, "confirm", confirm)
    counts = tasks.reconcile_autopay_checkouts()
    assert counts["confirmed"] == 1
    assert checkout_for(good).status == "authenticated"


# --- L3: email copy matches what happens --------------------------------------------------------


@pytest.mark.parametrize(
    "mechanism, sentence",
    [
        ("addon", "Your first month starts when your trial ends"),
        ("offer_id", "Your first month starts on the day you set up auto-pay"),
    ],
)
def test_trial_ending_email_copy(
    settings, trialing, fake_razorpay, django_capture_on_commit_callbacks, mechanism, sentence
):
    settings.BILLING_OFFER_MECHANISM = mechanism
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {"complete": "offer_half"}
    purchase = TrialPurchase.objects.get()
    with django_capture_on_commit_callbacks(execute=True):
        trial.send_trial_emails(now=purchase.trial_ends_at - timedelta(days=3))
    body = mail.outbox[-1].body
    assert sentence in body
    assert "campaigns, automations and the store" in body
    assert "sending" not in body.lower()
