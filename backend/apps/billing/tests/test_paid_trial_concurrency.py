"""The paid trial and the first-month offer under real concurrency: separate connections in
threads, against PostgreSQL."""

import pytest
from django.test import Client

from apps.billing import autopay, services, trial
from apps.billing.models import AutopayCheckout, BillingOrder, Invoice, TrialPurchase, TrialSettings

from .helpers import charge_prices_without_gst, order_paid_event, post_webhook
from .paid_trial_helpers import (
    HALF_COMPLETE,
    api,
    buy_trial,
    checkout_for,
    event_for,
    new_business,
    start_plan,
    subscription_row,
    verify,
)
from .test_promo_concurrency import race

pytestmark = pytest.mark.django_db(transaction=True)

ROUNDS = 3


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


def test_verify_and_webhook_racing_grant_the_offer_once(fake_razorpay):
    for number in range(ROUNDS):
        workspace, owner = new_business(f"Race {number}")
        buy_trial(workspace, fake_razorpay, payment_id=f"pay_trial{number}")
        session = start_plan(workspace)
        sub_id = session["subscription_id"]
        payment_id = f"pay_addon{number}"
        fake_razorpay.authenticate_subscription(sub_id, payment_id=payment_id)
        body = event_for(fake_razorpay, "subscription.authenticated", sub_id)

        checkout = checkout_for(session)
        entity = dict(fake_razorpay.subscriptions[sub_id])

        def by_verify(w=workspace, u=owner, s=sub_id, p=payment_id):
            return verify(api(u, w), s, p).status_code

        def by_webhook(b=body, n=number):
            return post_webhook(Client(), b, event_id=f"evt_r{n}").status_code

        def by_reconcile(c=checkout, e=entity):
            return autopay.confirm(c, e)

        results = race(by_verify, by_webhook, by_reconcile)

        assert results[:2] == [200, 200], results
        assert results[2] in ("confirmed", "duplicate"), results
        assert checkout_for(session).status == "authenticated"
        assert Invoice.objects.filter(payment_id=payment_id).count() == 1
        assert Invoice.objects.get(payment_id=payment_id).total_paise == HALF_COMPLETE
        assert TrialPurchase.objects.get(workspace=workspace).offer_checkout_id == (
            checkout_for(session).pk
        )
        assert subscription_row(workspace).status == "active"


def test_two_tabs_paying_the_trial_at_once_start_one_trial_and_refund_the_other(fake_razorpay):
    for number in range(ROUNDS):
        workspace, _ = new_business(f"Tabs {number}")
        first = trial.start_trial_checkout(workspace=workspace)["order_id"]
        TrialSettings.objects.filter(pk=1).update(trial_days=13 - number)
        second = trial.start_trial_checkout(workspace=workspace)["order_id"]
        TrialSettings.objects.filter(pk=1).update(trial_days=14)
        fake_razorpay.pay_order(first, payment_id=f"pay_a{number}")
        fake_razorpay.pay_order(second, payment_id=f"pay_b{number}")

        results = race(
            lambda o=first, n=number: services.fulfil_order(o, payment_id=f"pay_a{n}"),
            lambda o=second, n=number: services.fulfil_order(o, payment_id=f"pay_b{n}"),
        )

        assert results == [True, True], results
        assert TrialPurchase.objects.filter(workspace=workspace).count() == 1
        orders = BillingOrder.objects.filter(workspace=workspace, kind="trial")
        assert sorted(orders.values_list("status", flat=True)) == ["paid", "paid"]
        refunded = orders.exclude(refund_id="")
        assert refunded.count() == 1
        assert not TrialPurchase.objects.filter(billing_order=refunded.get()).exists()
        assert Invoice.objects.filter(workspace=workspace).count() == 1


def test_verify_and_order_paid_webhook_racing_fulfil_the_trial_once(fake_razorpay):
    from .helpers import order_signature

    for number in range(ROUNDS):
        workspace, owner = new_business(f"Paid {number}")
        order_id = trial.start_trial_checkout(workspace=workspace)["order_id"]
        payment_id = f"pay_t{number}"
        fake_razorpay.pay_order(order_id, payment_id=payment_id)

        def verify_order(o=order_id, p=payment_id, w=workspace, u=owner):
            return (
                api(u, w)
                .post(
                    "/api/v1/billing/subscription/verify/",
                    {
                        "razorpay_payment_id": p,
                        "razorpay_order_id": o,
                        "razorpay_signature": order_signature(p, o),
                    },
                    format="json",
                )
                .status_code
            )

        results = race(
            verify_order,
            lambda o=order_id, p=payment_id, n=number: (
                post_webhook(
                    Client(), order_paid_event(o, 9900, payment_id=p), event_id=f"evt_o{n}"
                ).status_code
            ),
        )

        assert results == [200, 200], results
        assert TrialPurchase.objects.filter(workspace=workspace).count() == 1
        assert Invoice.objects.filter(payment_id=payment_id).count() == 1
        assert not AutopayCheckout.objects.filter(workspace=workspace).exists()


def test_plan_change_checkout_racing_a_confirm_and_a_cancel_never_deadlocks(fake_razorpay):
    """L1: checkout rows are locked (by primary key) before the subscription everywhere."""
    for number in range(ROUNDS):
        workspace, _ = new_business(f"Locks {number}")
        buy_trial(workspace, fake_razorpay, payment_id=f"pay_lock{number}")
        session = start_plan(workspace)
        entity = fake_razorpay.authenticate_subscription(
            session["subscription_id"], payment_id=f"pay_lockaddon{number}"
        )
        autopay.confirm(checkout_for(session), entity)
        services.cancel_subscription(workspace=workspace, at_period_end=True)
        first = start_plan(workspace, plan="seller")
        second = start_plan(workspace, plan="marketer")
        for change in (first, second):
            fake_razorpay.authenticate_subscription(change["subscription_id"])
        entities = {
            change["subscription_id"]: dict(fake_razorpay.subscriptions[change["subscription_id"]])
            for change in (first, second)
        }

        def confirm_one(sub_id=first["subscription_id"], entities=entities):
            return autopay.confirm(
                AutopayCheckout.objects.get(razorpay_subscription_id=sub_id), entities[sub_id]
            )

        def confirm_other(sub_id=second["subscription_id"], entities=entities):
            return autopay.confirm(
                AutopayCheckout.objects.get(razorpay_subscription_id=sub_id), entities[sub_id]
            )

        def new_change(w=workspace):
            return start_plan(w, interval="annual")["subscription_id"]

        results = race(confirm_one, confirm_other, new_change)

        assert not any(isinstance(result, Exception) for result in results), results
        assert subscription_row(workspace).status == "active"
