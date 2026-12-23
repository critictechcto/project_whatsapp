"""The paid trial (docs/contracts/billing-paid-trial.md): new workspaces await payment, the trial
checkout, fulfilment, duplicates, once per business, settings snapshots, the API and emails."""

from datetime import timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing import services, tasks, trial
from apps.billing.models import (
    BillingOrder,
    Invoice,
    Subscription,
    TrialPurchase,
    TrialSettings,
)
from apps.billing.razorpay import RazorpayError
from apps.tenants.factories import WorkspaceFactory
from apps.whatsapp.factories import PhoneNumberFactory

from .helpers import (
    charge_prices_without_gst,
    make_active,
    order_paid_event,
    order_signature,
    post_webhook,
)
from .paid_trial_helpers import api, buy_trial, new_business, subscription_row

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    charge_prices_without_gst(settings)


# --- New workspaces -------------------------------------------------------------------------


def test_a_new_workspace_awaits_payment_on_the_trial_plan():
    workspace, _ = new_business()
    subscription = services.get_subscription(workspace)
    assert subscription.status == "awaiting_payment"
    assert subscription.plan_id == "complete"
    assert subscription.trial_ends_at is None


def test_production_default_is_awaiting_payment(settings):
    del settings.BILLING_NEW_SUBSCRIPTION_STATUS
    workspace = WorkspaceFactory()
    assert services.get_subscription(workspace).status == "awaiting_payment"


def test_existing_free_trials_are_left_alone(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "trialing"
    workspace, _ = new_business()
    before = services.get_subscription(workspace)
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    after = services.get_subscription(workspace)
    assert (after.status, after.trial_ends_at) == ("trialing", before.trial_ends_at)
    assert trial.trial_offer(after)["trial_unavailable_reason"] == "not_needed"


def test_cancel_while_awaiting_payment_changes_nothing():
    workspace, _ = new_business()
    subscription = services.cancel_subscription(workspace=workspace, at_period_end=True)
    assert subscription.status == "awaiting_payment"


def test_expire_trials_leaves_awaiting_payment_alone():
    workspace, _ = new_business()
    services.get_subscription(workspace)
    assert services.expire_trials(now=timezone.now() + timedelta(days=400)) == 0
    assert subscription_row(workspace).status == "awaiting_payment"


# --- Settings -------------------------------------------------------------------------------


def test_settings_row_is_created_with_the_defaults():
    row = trial.trial_settings()
    assert (row.pk, row.trial_price_paise, row.trial_days) == (1, 9900, 14)
    assert (row.first_month_discount_percent, row.offer_days_after_trial) == (50, 7)
    assert row.trial_on_sale is True


@pytest.mark.parametrize(
    "field, value",
    [
        ("trial_price_paise", 99),
        ("trial_price_paise", 99_901),
        ("trial_days", 0),
        ("trial_days", 31),
        ("first_month_discount_percent", 0),
        ("first_month_discount_percent", 91),
        ("offer_days_after_trial", 31),
    ],
)
def test_settings_limits_are_validated_and_enforced_by_the_database(field, value):
    row = trial.trial_settings()
    setattr(row, field, value)
    with pytest.raises(ValidationError):
        row.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        TrialSettings.objects.filter(pk=1).update(**{field: value})


def test_there_is_only_one_settings_row():
    trial.trial_settings()
    with pytest.raises(IntegrityError), transaction.atomic():
        TrialSettings.objects.create(id=2)


# --- Checkout -------------------------------------------------------------------------------


def test_trial_checkout_creates_a_razorpay_order_with_the_snapshot(fake_razorpay):
    workspace, owner = new_business()
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["provider"] == "razorpay"
    assert body["payment_mode"] == "one_time"
    assert body["amount_paise"] == 9900
    assert body["key_id"] == "rzp_test_key"
    assert body["description"] == "UpChatz 14-day trial of the Complete plan"
    [call] = fake_razorpay.calls_to("create_order")
    assert call["amount"] == 9900
    assert call["notes"]["kind"] == "trial"
    order = BillingOrder.objects.get(order_id=body["order_id"])
    assert (order.kind, order.trial_price_paise, order.trial_days) == ("trial", 9900, 14)
    assert (order.trial_discount_percent, order.trial_offer_days_after_trial) == (50, 7)
    assert subscription_row(workspace).status == "awaiting_payment"


def test_trial_amount_adds_gst_at_the_buyers_state(settings, fake_razorpay):
    settings.BILLING_GST_ENABLED = True
    workspace, owner = new_business()  # Maharashtra buyer, Karnataka seller: 18% IGST
    body = api(owner, workspace).post("/api/v1/billing/trial/checkout/").json()
    assert body["amount_paise"] == 11682


def test_trial_checkout_is_owner_only():
    workspace, _ = new_business()
    from apps.accounts.factories import UserFactory
    from apps.tenants.factories import MembershipFactory

    admin = UserFactory()
    MembershipFactory(workspace=workspace, user=admin, role="admin")
    response = api(admin, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.status_code == 403


def test_trial_checkout_needs_a_billing_profile():
    workspace, owner = new_business(profile=False)
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "billing_profile_required"


def test_trial_not_on_sale_is_refused():
    TrialSettings.objects.update_or_create(pk=1, defaults={"trial_on_sale": False})
    workspace, owner = new_business()
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "trial_not_available"


def test_trial_needs_awaiting_payment(fake_razorpay):
    workspace, owner = new_business()
    make_active(workspace)
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.json()["error"]["code"] == "trial_not_available"
    assert not fake_razorpay.calls_to("create_order")


def test_razorpay_down_is_503(fake_razorpay):
    workspace, owner = new_business()
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"
    assert not BillingOrder.objects.filter(workspace=workspace).exists()


def test_double_clicks_and_two_tabs_reuse_the_open_order(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    first = client.post("/api/v1/billing/trial/checkout/").json()
    second = client.post("/api/v1/billing/trial/checkout/").json()
    assert first["order_id"] == second["order_id"]
    assert len(fake_razorpay.calls_to("create_order")) == 1


def test_a_settings_change_makes_a_new_order(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    first = client.post("/api/v1/billing/trial/checkout/").json()
    TrialSettings.objects.filter(pk=1).update(trial_price_paise=14900)
    second = client.post("/api/v1/billing/trial/checkout/").json()
    assert first["order_id"] != second["order_id"]
    assert second["amount_paise"] == 14900


def test_an_open_order_that_was_paid_is_fulfilled_and_reported(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    order_id = client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_tab1")

    response = client.post("/api/v1/billing/trial/checkout/")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_paid"
    assert subscription_row(workspace).status == "trialing"
    assert TrialPurchase.objects.filter(workspace=workspace).count() == 1


def test_an_order_razorpay_doesnt_know_is_replaced(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    first = client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    del fake_razorpay.orders[first]
    second = client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    assert second != first
    assert BillingOrder.objects.get(order_id=first).status == "failed"


# --- Fulfilment -----------------------------------------------------------------------------


def test_verify_starts_the_trial_from_the_payment(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    order_id = client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_trial1")

    response = client.post(
        "/api/v1/billing/subscription/verify/",
        {
            "razorpay_payment_id": "pay_trial1",
            "razorpay_order_id": order_id,
            "razorpay_signature": order_signature("pay_trial1", order_id),
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "trialing"
    assert body["can_send"] is True
    purchase = TrialPurchase.objects.get(workspace=workspace)
    assert purchase.trial_ends_at - purchase.trial_started_at == timedelta(days=14)
    assert purchase.offer_ends_at - purchase.trial_ends_at == timedelta(days=7)
    assert (purchase.price_paise, purchase.amount_paise, purchase.discount_percent) == (
        9900,
        9900,
        50,
    )
    assert purchase.owner == owner
    assert purchase.owner_email == owner.email.lower()
    subscription = subscription_row(workspace)
    assert (subscription.plan_id, subscription.trial_ends_at) == (
        "complete",
        purchase.trial_ends_at,
    )
    assert subscription.provider == ""
    assert subscription.activated_at is None
    invoice = Invoice.objects.get(payment_id="pay_trial1")
    assert invoice.total_paise == 9900
    assert invoice.description == "14-day trial of the Complete plan"
    assert (invoice.period_start, invoice.period_end) == (
        purchase.trial_started_at,
        purchase.trial_ends_at,
    )


def test_bad_signature_is_refused(fake_razorpay):
    workspace, owner = new_business()
    client = api(owner, workspace)
    order_id = client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_trial1")
    response = client.post(
        "/api/v1/billing/subscription/verify/",
        {
            "razorpay_payment_id": "pay_trial1",
            "razorpay_order_id": order_id,
            "razorpay_signature": "0" * 64,
        },
        format="json",
    )
    assert response.status_code == 400
    assert subscription_row(workspace).status == "awaiting_payment"


def test_webhook_starts_the_trial_once_with_the_amount_checked(client, fake_razorpay):
    workspace, owner = new_business()
    order_id = api(owner, workspace).post("/api/v1/billing/trial/checkout/").json()["order_id"]

    wrong = post_webhook(client, order_paid_event(order_id, 100), event_id="evt_wrong")
    assert wrong.json() == {"status": "ignored"}
    assert subscription_row(workspace).status == "awaiting_payment"

    first = post_webhook(client, order_paid_event(order_id, 9900, payment_id="pay_w1"))
    again = post_webhook(
        client, order_paid_event(order_id, 9900, payment_id="pay_w1"), event_id="evt_2"
    )
    assert first.json() == {"status": "processed"}
    assert again.json() == {"status": "duplicate"}
    assert subscription_row(workspace).status == "trialing"
    assert Invoice.objects.filter(workspace=workspace).count() == 1


def test_verify_and_webhook_both_arriving_fulfil_once(client, fake_razorpay):
    workspace, owner = new_business()
    api_client = api(owner, workspace)
    order_id = api_client.post("/api/v1/billing/trial/checkout/").json()["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_t1")
    post_webhook(client, order_paid_event(order_id, 9900, payment_id="pay_t1"))
    response = api_client.post(
        "/api/v1/billing/subscription/verify/",
        {
            "razorpay_payment_id": "pay_t1",
            "razorpay_order_id": order_id,
            "razorpay_signature": order_signature("pay_t1", order_id),
        },
        format="json",
    )
    assert response.json()["status"] == "trialing"
    assert TrialPurchase.objects.count() == 1
    assert Invoice.objects.count() == 1


def test_a_second_trial_payment_is_refunded_once(fake_razorpay, django_capture_on_commit_callbacks):
    workspace, _owner = new_business()
    first = trial.start_trial_checkout(workspace=workspace)["order_id"]
    # A second tab opened before the first paid: same snapshot, so make it differ.
    TrialSettings.objects.filter(pk=1).update(trial_days=10)
    second = trial.start_trial_checkout(workspace=workspace)["order_id"]
    assert first != second
    fake_razorpay.pay_order(first, payment_id="pay_one")
    fake_razorpay.pay_order(second, payment_id="pay_two")

    services.fulfil_order(first, payment_id="pay_one")
    with django_capture_on_commit_callbacks(execute=True):
        services.fulfil_order(second, payment_id="pay_two")
    with django_capture_on_commit_callbacks(execute=True):
        services.fulfil_order(second, payment_id="pay_two")  # a late webhook: nothing more

    purchase = TrialPurchase.objects.get(workspace=workspace)
    assert purchase.billing_order.order_id == first
    assert purchase.trial_days == 14
    duplicate = BillingOrder.objects.get(order_id=second)
    assert duplicate.status == "paid"
    assert duplicate.refund_id.startswith("rfnd_")
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert refund["payment_id"] == "pay_two"
    assert refund["amount"] == duplicate.amount_paise
    assert refund["notes"]["reason"] == "duplicate_trial"
    assert not Invoice.objects.filter(payment_id="pay_two").exists()
    # The reconcile sweep doesn't refund it again either.
    assert tasks.reconcile_autopay_checkouts()["trial_refunds"] == 0


def test_a_refund_that_failed_is_retried_by_the_reconcile_task(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay, payment_id="pay_one")
    order = BillingOrder.objects.create(
        workspace=workspace,
        kind="trial",
        provider="razorpay",
        order_id="order_late",
        plan_id="complete",
        interval="monthly",
        amount_paise=9900,
        trial_price_paise=9900,
        trial_days=10,
        trial_discount_percent=50,
        trial_offer_days_after_trial=7,
    )
    fake_razorpay.payment_by_id["pay_late"] = {
        "id": "pay_late",
        "amount": 9900,
        "status": "captured",
        "amount_refunded": 0,
    }
    # Paid late; the queued refund never ran (on_commit callbacks aren't run here).
    services.fulfil_order("order_late", payment_id="pay_late")
    assert tasks.reconcile_autopay_checkouts()["trial_refunds"] == 0  # too recent
    BillingOrder.objects.filter(pk=order.pk).update(
        updated_at=timezone.now() - timedelta(minutes=20)
    )

    assert tasks.reconcile_autopay_checkouts()["trial_refunds"] == 1
    assert tasks.reconcile_autopay_checkouts()["trial_refunds"] == 0
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert (refund["payment_id"], refund["amount"]) == ("pay_late", 9900)


def test_a_trial_paid_after_a_plan_started_is_refunded(fake_razorpay):
    workspace, _ = new_business()
    order_id = trial.start_trial_checkout(workspace=workspace)["order_id"]
    make_active(workspace)
    fake_razorpay.pay_order(order_id, payment_id="pay_late")
    services.fulfil_order(order_id, payment_id="pay_late")
    trial.refund_trial_order(BillingOrder.objects.get(order_id=order_id).pk)

    assert subscription_row(workspace).status == "active"
    assert not TrialPurchase.objects.exists()
    assert BillingOrder.objects.get(order_id=order_id).refund_id


def test_a_refund_razorpay_already_made_isnt_repeated(fake_razorpay):
    workspace, _ = new_business()
    order_id = trial.start_trial_checkout(workspace=workspace)["order_id"]
    make_active(workspace)
    fake_razorpay.pay_order(order_id, payment_id="pay_late")
    fake_razorpay.payment_by_id["pay_late"]["amount_refunded"] = 9900
    services.fulfil_order(order_id, payment_id="pay_late")
    trial.refund_trial_order(BillingOrder.objects.get(order_id=order_id).pk)
    assert BillingOrder.objects.get(order_id=order_id).refund_id == "already_refunded"
    assert not fake_razorpay.calls_to("refund_payment")


def test_settings_edits_dont_change_an_existing_purchase(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    purchase = TrialPurchase.objects.get(workspace=workspace)
    TrialSettings.objects.filter(pk=1).update(
        trial_price_paise=19900, trial_days=7, first_month_discount_percent=20
    )
    purchase.refresh_from_db()
    assert (purchase.price_paise, purchase.trial_days, purchase.discount_percent) == (9900, 14, 50)
    offer = trial.trial_offer(services.get_subscription(workspace))["offer"]
    assert offer["discount_percent"] == 50


def test_an_order_snapshot_wins_over_settings_changed_before_payment(fake_razorpay):
    workspace, _ = new_business()
    order_id = trial.start_trial_checkout(workspace=workspace)["order_id"]
    TrialSettings.objects.filter(pk=1).update(trial_days=3, first_month_discount_percent=10)
    fake_razorpay.pay_order(order_id, payment_id="pay_t")
    services.fulfil_order(order_id, payment_id="pay_t")
    purchase = TrialPurchase.objects.get(workspace=workspace)
    assert (purchase.trial_days, purchase.discount_percent) == (14, 50)


def test_expire_trials_ends_a_paid_trial(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    purchase = TrialPurchase.objects.get(workspace=workspace)
    assert services.expire_trials(now=purchase.trial_ends_at + timedelta(minutes=1)) == 1
    assert subscription_row(workspace).status == "expired"


# --- Once per business ----------------------------------------------------------------------


def test_the_same_workspace_cant_buy_twice(fake_razorpay):
    workspace, owner = new_business()
    buy_trial(workspace, fake_razorpay)
    Subscription.objects.filter(workspace=workspace).update(status="awaiting_payment")
    response = api(owner, workspace).post("/api/v1/billing/trial/checkout/")
    assert response.json()["error"]["code"] == "trial_already_used"


def test_the_same_owner_cant_buy_in_another_workspace(fake_razorpay):
    workspace, owner = new_business()
    buy_trial(workspace, fake_razorpay)
    second = WorkspaceFactory(created_by=owner)
    from apps.tenants.factories import MembershipFactory

    MembershipFactory(workspace=second, user=owner, role="owner")
    response = api(owner, second).post("/api/v1/billing/trial/checkout/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "trial_already_used"


def test_the_same_email_counts_even_after_the_workspace_and_account_are_gone(fake_razorpay):
    workspace, owner = new_business(email="Asha@Example.com")
    buy_trial(workspace, fake_razorpay)
    email = owner.email
    workspace.delete()
    owner.delete()
    assert TrialPurchase.objects.filter(owner_email="asha@example.com").exists()

    again, new_owner = new_business("Asha Again", email=email.upper())
    response = api(new_owner, again).post("/api/v1/billing/trial/checkout/")
    assert response.json()["error"]["code"] == "trial_already_used"


def test_a_number_from_a_purchase_counts(fake_razorpay):
    workspace, _ = new_business()
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 98765 43210")
    buy_trial(workspace, fake_razorpay)
    assert TrialPurchase.objects.get().whatsapp_numbers == ["+919876543210"]
    workspace.delete()

    other, owner = new_business("Other")
    PhoneNumberFactory(waba__workspace=other, display_phone_number="+919876543210")
    response = api(owner, other).post("/api/v1/billing/trial/checkout/")
    assert response.json()["error"]["code"] == "trial_already_used"


def test_a_number_connected_to_a_workspace_with_a_trial_counts(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 90000 11111")

    other, _owner = new_business("Other")
    PhoneNumberFactory(waba__workspace=other, display_phone_number="+91-90000-11111")
    assert trial.used_by_business(other)
    assert trial.trial_offer(services.get_subscription(other))["trial_unavailable_reason"] == (
        "already_used"
    )


def test_an_unrelated_business_can_buy(fake_razorpay):
    workspace, _ = new_business()
    PhoneNumberFactory(waba__workspace=workspace, display_phone_number="+91 90000 11111")
    buy_trial(workspace, fake_razorpay)
    other, _ = new_business("Other")
    PhoneNumberFactory(waba__workspace=other, display_phone_number="+91 90000 22222")
    assert not trial.used_by_business(other)


# --- API ------------------------------------------------------------------------------------


def test_public_plans_show_the_trial(client):
    body = client.get("/api/v1/billing/public-plans/").json()
    assert body["trial"] == {
        "price_paise": 9900,
        "amount_paise": 9900,
        "days": 14,
        "first_month_discount_percent": 50,
        "offer_days_after_trial": 7,
    }
    assert all(plan["first_month_offer"] is None for plan in body["plans"])


def test_public_plans_trial_is_null_when_not_on_sale(client):
    TrialSettings.objects.update_or_create(pk=1, defaults={"trial_on_sale": False})
    assert client.get("/api/v1/billing/public-plans/").json()["trial"] is None


def test_subscription_api_before_payment():
    workspace, owner = new_business()
    body = api(owner, workspace).get("/api/v1/billing/subscription/").json()
    assert body["status"] == "awaiting_payment"
    assert body["can_send"] is False
    assert body["next_charge"] is None
    assert body["trial_offer"] == {
        "can_buy_trial": True,
        "trial_unavailable_reason": None,
        "trial": {"price_paise": 9900, "amount_paise": 9900, "days": 14},
        "purchased": False,
        "trial_ends_at": None,
        "offer": None,
        "offer_used": False,
    }


def test_subscription_api_during_a_paid_trial(fake_razorpay):
    workspace, owner = new_business()
    buy_trial(workspace, fake_razorpay)
    purchase = TrialPurchase.objects.get()
    body = api(owner, workspace).get("/api/v1/billing/subscription/").json()
    offer = body["trial_offer"]
    assert offer["can_buy_trial"] is False
    assert offer["trial_unavailable_reason"] == "already_used"
    assert offer["purchased"] is True
    assert offer["trial"] is None
    assert offer["offer"]["discount_percent"] == 50
    assert parse_datetime(offer["offer"]["ends_at"]) == purchase.offer_ends_at
    plans = api(owner, workspace).get("/api/v1/billing/plans/").json()
    complete = next(plan for plan in plans if plan["id"] == "complete")
    assert complete["first_month_offer"]["first_charge_paise"] == 99_950
    assert complete["first_month_offer"]["list_price_paise"] == 199_900
    assert complete["first_month_offer"]["recurring_charge_paise"] == 199_900


def test_offer_closes_after_the_grace_days(fake_razorpay):
    workspace, _owner = new_business()
    buy_trial(workspace, fake_razorpay)
    purchase = TrialPurchase.objects.get()
    after = purchase.offer_ends_at + timedelta(seconds=1)
    assert trial.trial_offer(services.get_subscription(workspace), now=after)["offer"] is None
    plan = services.trial_plan()
    assert trial.offer_quote(workspace, plan, "monthly", now=after) is None
    assert trial.offer_quote(workspace, plan, "annual") is None


# --- Emails ---------------------------------------------------------------------------------


def test_trial_started_email_goes_out_once(fake_razorpay, django_capture_on_commit_callbacks):
    workspace, _owner = new_business()
    with django_capture_on_commit_callbacks(execute=True):
        buy_trial(workspace, fake_razorpay)
    trial.queue_trial_started_emails(TrialPurchase.objects.get().pk)
    subjects = [message.subject for message in mail.outbox]
    assert subjects.count("Your 14-day UpChatz trial has started") == 2  # owner + billing email
    body = mail.outbox[0].body
    assert "₹99" in body
    assert "50% off your first month" in body
    assert "free" not in body.lower()


def test_trial_ending_and_offer_ending_emails(fake_razorpay, django_capture_on_commit_callbacks):
    workspace, _owner = new_business()
    buy_trial(workspace, fake_razorpay)
    purchase = TrialPurchase.objects.get()

    three_days = purchase.trial_ends_at - timedelta(days=3)
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=three_days) == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=three_days) == 0
    message = mail.outbox[-1]
    assert "Your UpChatz trial ends on" in message.subject
    assert "₹999.50 for the first month, then ₹1,999 a month" in message.body
    assert "free" not in message.body.lower()

    one_day = purchase.trial_ends_at - timedelta(days=1)
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=one_day) == 1
    assert mail.outbox[-1].subject == "Your UpChatz trial ends soon"

    Subscription.objects.filter(workspace=workspace).update(status="expired")
    offer_ending = purchase.offer_ends_at - timedelta(days=1)
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=offer_ending) == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=offer_ending) == 0
    assert "discount" in mail.outbox[0].subject


def test_no_trial_ending_email_once_a_plan_is_active(fake_razorpay):
    workspace, _owner = new_business()
    buy_trial(workspace, fake_razorpay)
    make_active(workspace)
    purchase = TrialPurchase.objects.get()
    assert trial.send_trial_emails(now=purchase.trial_ends_at - timedelta(days=2)) == 0


# --- Demo -----------------------------------------------------------------------------------


def test_demo_seed_gives_a_paid_trial(settings):
    from apps.billing import demo

    workspace, _ = new_business()
    demo.seed(workspace)
    demo.seed(workspace)
    subscription = subscription_row(workspace)
    assert subscription.status == "trialing"
    assert TrialPurchase.objects.filter(workspace=workspace).count() == 1
