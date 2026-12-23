"""Promo codes for UpChatz plans (docs/contracts/billing-promo-codes.md): who may use one, the
amounts, checkout, what a payment records, roles and throttling. Invoices and emails are in
``test_promo_invoices``, threads in ``test_promo_concurrency``."""

import logging
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.throttling import SimpleRateThrottle

from apps.accounts.factories import UserFactory
from apps.billing import promo_codes, services
from apps.billing.models import (
    BillingOrder,
    BillingProfile,
    Invoice,
    Plan,
    PromoCode,
    PromoHold,
    PromoRedemption,
    RazorpayPlan,
    Subscription,
)
from apps.billing.razorpay import RazorpayError
from apps.tenants.factories import MembershipFactory, WorkspaceFactory
from common.roles import Role
from common.testing import make_api_client

from .helpers import (
    MAHARASHTRA_PROFILE,
    charge_prices_without_gst,
    make_active,
    make_cashfree_active,
    make_promo,
    make_razorpay_prepaid_active,
    order_paid_event,
    order_signature,
    pay_order,
    paying_workspace,
    post_webhook,
    set_monthly_charge,
    start_promo_order,
)

pytestmark = pytest.mark.django_db

CHECK = "/api/v1/billing/promo-codes/check/"
CHECKOUT = "/api/v1/billing/subscription/checkout/"
VERIFY = "/api/v1/billing/subscription/verify/"


@pytest.fixture(autouse=True)
def _pay_once_and_promo_codes_on(settings):
    """Pay once and promo codes are off for customers (billing-paid-trial.md); their kept code is
    tested with both switched back on."""
    settings.BILLING_PAY_ONCE_ENABLED = True
    settings.BILLING_PROMO_CODES_ENABLED = True


@pytest.fixture(autouse=True)
def _razorpay_without_gst(settings):
    charge_prices_without_gst(settings)


@pytest.fixture
def profile(workspace):
    return BillingProfile.objects.create(workspace=workspace, **MAHARASHTRA_PROFILE)


def check(client, code="HELLO"):
    return client.post(CHECK, {"code": code}, format="json")


def checkout(client, code="HELLO", plan="complete", interval="monthly", mode="one_time"):
    body = {"plan_id": plan, "interval": interval, "payment_mode": mode}
    if code is not None:
        body["promo_code"] = code
    return client.post(CHECKOUT, body, format="json")


def verify_body(order_id, payment_id="pay_1"):
    return {
        "razorpay_payment_id": payment_id,
        "razorpay_order_id": order_id,
        "razorpay_signature": order_signature(payment_id, order_id),
    }


def error_code(response, status=409) -> str:
    assert response.status_code == status, response.content
    body = response.json()["error"]
    if status == 409:
        assert body["details"] is None
        assert body["message"]
    return body["code"]


def make_use(promo, workspace):
    return PromoRedemption.objects.create(
        promo_code=promo,
        workspace=workspace,
        plan_id="complete",
        list_price_paise=2,
        discount_paise=1,
        amount_paise=1,
        redeemed_at=timezone.now(),
    )


# --- Checking a code ------------------------------------------------------------------------


def test_check_quotes_every_plan_on_sale_and_writes_nothing(auth_client, workspace):
    make_promo(percent_off=15)

    response = check(auth_client(), "  hello ")

    assert response.status_code == 200, response.content
    assert response.json() == {
        "code": "HELLO",
        "percent_off": 15,
        "interval": "monthly",
        "payment_mode": "one_time",
        "plans": [
            {
                "plan_id": slug,
                "list_price_paise": price,
                "discount_paise": discount,
                "price_paise": price - discount,
                "amount_paise": price - discount,
            }
            for slug, price, discount in (
                ("marketer", 99900, 14985),
                ("seller", 149900, 22485),
                ("complete", 199900, 29985),
            )
        ],
    }
    assert not PromoHold.objects.exists()
    assert not Subscription.objects.filter(workspace=workspace).exists()
    assert not BillingProfile.objects.filter(workspace=workspace).exists()


def test_check_lists_only_eligible_plans_with_a_price(auth_client, settings):
    # growth isn't on sale and seller has no price.
    make_promo(plans=["seller", "complete", "growth"])
    settings.RAZORPAY_PLAN_IDS = {"complete": settings.RAZORPAY_PLAN_IDS["complete"]}

    assert [plan["plan_id"] for plan in check(auth_client()).json()["plans"]] == ["complete"]


def test_check_without_any_plan_to_buy_is_wrong_plan(auth_client, fake_razorpay):
    make_promo()
    RazorpayPlan.objects.all().delete()
    fake_razorpay.fail_with = RazorpayError("down", status_code=502)

    assert error_code(check(auth_client())) == "promo_code_wrong_plan"


def test_check_for_retired_plans_only_is_wrong_plan(auth_client):
    make_promo(plans=["growth"])

    assert error_code(check(auth_client())) == "promo_code_wrong_plan"


@pytest.mark.parametrize("typed", ["hello", " HELLO ", "\uff28\uff25\uff2c\uff2c\uff2f", "HeLLo\t"])
def test_codes_are_found_however_they_are_typed(auth_client, typed):
    make_promo()

    assert check(auth_client(), typed).json()["code"] == "HELLO"


@pytest.mark.parametrize("typed", ["", "   ", "NOPE", "a", "HE LLO", "HELLO'--", "X" * 5000])
def test_unknown_and_malformed_codes_are_invalid(auth_client, typed):
    make_promo()

    assert error_code(check(auth_client(), typed)) == "promo_code_invalid"


def test_the_code_field_is_required(auth_client):
    assert error_code(auth_client().post(CHECK, {}, format="json"), 400) == "invalid"


def test_off_unstarted_and_unknown_codes_answer_the_same(auth_client):
    make_promo("OFF1", is_active=False)
    make_promo("LATER", valid_from=timezone.now() + timedelta(hours=1))

    answers = {check(auth_client(), code).content for code in ("OFF1", "LATER", "NEVER")}

    assert len(answers) == 1


def test_errors_come_in_the_contract_order(auth_client, workspace, profile):
    """Everything is wrong at first; each fix uncovers the next error."""
    client = auth_client()
    promo = make_promo(
        plans=["seller"],
        max_uses=1,
        valid_until=timezone.now() - timedelta(minutes=1),
        is_active=False,
    )
    others_use = make_use(promo, WorkspaceFactory())
    own_use = make_use(make_promo("EARLIER"), workspace)
    make_razorpay_prepaid_active(workspace)

    assert error_code(checkout(client, mode="autopay")) == "promo_code_invalid"
    PromoCode.objects.filter(pk=promo.pk).update(is_active=True)
    assert error_code(checkout(client, mode="autopay")) == "promo_code_not_applicable"
    assert error_code(checkout(client, interval="annual")) == "promo_code_not_applicable"
    assert error_code(checkout(client)) == "promo_code_expired"
    PromoCode.objects.filter(pk=promo.pk).update(valid_until=None)
    assert error_code(checkout(client)) == "promo_code_already_used"
    own_use.delete()
    assert error_code(checkout(client)) == "promo_code_new_customers_only"
    Subscription.objects.filter(workspace=workspace).update(
        provider="", activated_at=None, status="trialing", prepaid=False
    )
    assert error_code(checkout(client)) == "promo_code_used_up"
    others_use.delete()
    assert error_code(checkout(client)) == "promo_code_wrong_plan"
    assert check(client).status_code == 200  # the code works, only not for that plan
    assert checkout(client, plan="seller").status_code == 200


def test_cashfree_never_takes_a_code(auth_client, profile, settings, fake_cashfree):
    settings.BILLING_PROVIDER = "cashfree"
    make_promo()

    assert error_code(check(auth_client())) == "promo_code_not_applicable"
    assert error_code(checkout(auth_client())) == "promo_code_not_applicable"
    assert fake_cashfree.calls == []


def test_autopay_is_the_default_mode_and_takes_no_code(auth_client, profile):
    make_promo()
    body = {"plan_id": "complete", "interval": "monthly", "promo_code": "HELLO"}

    response = auth_client().post(CHECKOUT, body, format="json")

    assert error_code(response) == "promo_code_not_applicable"


# --- New customers only ---------------------------------------------------------------------


def _lapsed(workspace):
    make_razorpay_prepaid_active(workspace, days_left=-1)
    services.expire_prepaid()


def _cancelled(workspace):
    make_active(workspace)
    Subscription.objects.filter(workspace=workspace).update(status="cancelled")


def _reopened_autopay_checkout(workspace):
    subscription = make_active(workspace)
    subscription.provider, subscription.status = "razorpay", "cancelled"
    subscription.activated_at, subscription.razorpay_subscription_id = None, "sub_again"
    subscription.save()


def _paid_order_only(workspace):
    BillingOrder.objects.create(
        workspace=workspace,
        provider="razorpay",
        order_id="order_old",
        plan_id="seller",
        interval="monthly",
        amount_paise=100,
        status="paid",
    )


def _invoice_only(workspace):
    now = timezone.now()
    services.create_paid_invoice(
        subscription=services.get_subscription(workspace),
        payment_id="pay_old",
        issued_at=now,
        period_start=now,
        period_end=now,
        amount_paid_paise=100,
    )


@pytest.mark.parametrize(
    "paid_before",
    [
        make_active,
        make_razorpay_prepaid_active,
        make_cashfree_active,
        _lapsed,
        _cancelled,
        _reopened_autopay_checkout,
        _paid_order_only,
        _invoice_only,
    ],
)
def test_anyone_who_paid_before_is_refused(auth_client, workspace, profile, paid_before):
    make_promo()
    paid_before(workspace)

    assert error_code(check(auth_client())) == "promo_code_new_customers_only"
    assert error_code(checkout(auth_client())) == "promo_code_new_customers_only"
    assert not PromoHold.objects.exists()


@pytest.mark.parametrize("status", ["trialing", "expired", "cancelled"])
def test_a_trial_in_any_state_is_not_a_payment(auth_client, workspace, profile, status):
    make_promo()
    services.get_subscription(workspace)
    Subscription.objects.filter(workspace=workspace).update(status=status)

    assert checkout(auth_client()).status_code == 200


def test_an_unpaid_autopay_checkout_is_not_a_payment(auth_client, profile):
    make_promo()
    assert checkout(auth_client(), None, mode="autopay").status_code == 200

    assert checkout(auth_client()).status_code == 200


# --- Amounts --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "percent", "discount"),
    [
        (99900, 10, 9990),
        (149950, 33, 49484),  # 49483.5
        (50, 1, 1),  # 0.5
        (49, 1, 0),  # 0.49
        (99999, 7, 7000),  # 6999.93
        (100001, 90, 90001),  # 90000.9
        (3, 50, 2),  # 1.5
    ],
)
def test_the_discount_is_rounded_once_half_up(price, percent, discount):
    assert promo_codes.discount_for(price, percent) == discount


def test_an_amount_below_razorpays_minimum_is_refused_before_anything_is_created(
    auth_client, profile, fake_razorpay
):
    make_promo(percent_off=90)
    set_monthly_charge("complete", 1000)
    assert checkout(auth_client()).json()["amount_paise"] == 100  # exactly 1 rupee
    PromoHold.objects.all().delete()
    fake_razorpay.calls.clear()
    set_monthly_charge("complete", 990)

    assert error_code(checkout(auth_client())) == "promo_code_wrong_plan"
    assert "complete" not in [plan["plan_id"] for plan in check(auth_client()).json()["plans"]]
    assert fake_razorpay.calls == []
    assert not PromoHold.objects.exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"percent_off": 0},
        {"percent_off": 91},
        {"max_uses": 0},
        {"code": "AB"},
        {"code": "HAS SPACE"},
        {"valid_from": timezone.now(), "valid_until": timezone.now() - timedelta(days=1)},
    ],
)
def test_the_database_refuses_impossible_codes(fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        PromoCode.objects.create(**{"code": "HELLO", "percent_off": 5, **fields})


def test_the_database_refuses_an_order_with_half_a_discount(workspace, profile):
    make_promo()
    start_promo_order(workspace)

    for fields in ({"list_price_paise": None}, {"promo_code": None}, {"discount_percent": None}):
        with pytest.raises(IntegrityError), transaction.atomic():
            BillingOrder.objects.update(**fields)


# --- Checkout -------------------------------------------------------------------------------


def test_a_discounted_checkout(auth_client, workspace, profile, fake_razorpay):
    promo = make_promo(max_uses=3)

    response = checkout(auth_client(), "hello")

    assert response.status_code == 200, response.content
    session = response.json()
    assert session == {
        "provider": "razorpay",
        "payment_mode": "one_time",
        "name": "UpChatz",
        "description": "Complete plan for one month: ₹1,699.15 with promo code HELLO",
        "prefill": {"name": profile.legal_name, "email": profile.email},
        "key_id": "rzp_test_key",
        "subscription_id": None,
        "order_id": "order_fake000001",
        "payment_session_id": None,
        "mode": None,
        "amount_paise": 169915,
        "terms": None,
    }
    [call] = fake_razorpay.calls_to("create_order")
    assert (call["amount"], call["notes"]["promo_code"]) == (169915, "HELLO")
    order = BillingOrder.objects.get()
    assert (order.promo_code, order.discount_percent, order.list_price_paise) == (promo, 15, 199900)
    assert (order.discount_paise, order.amount_paise) == (29985, 169915)
    hold = PromoHold.objects.get(workspace=workspace)
    assert hold.promo_code == promo
    assert timedelta(minutes=29) < hold.expires_at - timezone.now() <= timedelta(minutes=30)
    assert Subscription.objects.get(workspace=workspace).status == "trialing"
    assert not PromoRedemption.objects.exists()


def test_an_amount_sent_by_the_client_is_ignored(auth_client, profile):
    make_promo()
    body = {
        "plan_id": "complete",
        "interval": "monthly",
        "payment_mode": "one_time",
        "promo_code": "HELLO",
        "amount_paise": 100,
        "percent_off": 90,
    }

    assert auth_client().post(CHECKOUT, body, format="json").json()["amount_paise"] == 169915


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_a_checkout_without_a_code_is_as_before(auth_client, profile, fake_razorpay, blank):
    session = checkout(auth_client(), blank).json()

    assert session["amount_paise"] == 199900
    assert session["description"] == "Complete plan: ₹1,999 per month"
    assert set(fake_razorpay.calls_to("create_order")[0]["notes"]) == {
        "workspace_id",
        "plan",
        "interval",
    }
    order = BillingOrder.objects.get()
    assert (order.promo_code, order.discount_percent, order.list_price_paise) == (None, None, None)
    assert order.discount_paise == 0
    # Two checkouts without a code still make two orders.
    assert checkout(auth_client(), blank).json()["order_id"] != session["order_id"]


def test_the_same_checkout_reuses_the_unpaid_order(auth_client, profile, fake_razorpay):
    make_promo()
    first = checkout(auth_client()).json()
    fake_razorpay.fail_order_payment(first["order_id"])  # "attempted" is still unpaid
    PromoHold.objects.update(expires_at=timezone.now() + timedelta(minutes=1))

    second = checkout(auth_client()).json()

    assert second == first
    assert len(fake_razorpay.calls_to("create_order")) == 1
    assert BillingOrder.objects.count() == 1
    assert PromoHold.objects.get().expires_at > timezone.now() + timedelta(minutes=29)


def test_a_changed_checkout_gets_its_own_order(auth_client, profile):
    client = auth_client()
    make_promo()
    make_promo("SECOND", percent_off=20)
    full = checkout(client, None).json()
    added = checkout(client).json()
    other_plan = checkout(client, plan="seller").json()
    other_code = checkout(client, "SECOND").json()
    assert PromoHold.objects.get().promo_code.code == "SECOND"
    set_monthly_charge("complete", 209900)
    new_price = checkout(client, "SECOND").json()
    set_monthly_charge("complete", 199900)
    removed = checkout(client, None).json()
    assert not PromoHold.objects.exists()

    sessions = (full, added, other_plan, other_code, new_price, removed)
    assert len({session["order_id"] for session in sessions}) == len(sessions)
    assert [session["amount_paise"] for session in sessions] == [
        199900,
        169915,
        127415,
        159920,
        167920,
        199900,
    ]
    assert checkout(client).json()["order_id"] == added["order_id"]


def test_a_reused_order_that_was_paid_is_fulfilled(auth_client, workspace, profile, fake_razorpay):
    make_promo()
    order_id = checkout(auth_client()).json()["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_real")

    assert error_code(checkout(auth_client())) == "already_paid"

    assert Subscription.objects.get(workspace=workspace).status == "active"
    assert BillingOrder.objects.get().payment_id == "pay_real"
    assert PromoRedemption.objects.count() == 1
    assert not PromoHold.objects.exists()


def test_an_order_razorpay_does_not_know_is_replaced(auth_client, profile, fake_razorpay):
    make_promo()
    first = checkout(auth_client()).json()["order_id"]
    del fake_razorpay.orders[first]

    second = checkout(auth_client()).json()["order_id"]

    assert second != first
    assert BillingOrder.objects.get(order_id=first).status == "failed"
    assert checkout(auth_client()).json()["order_id"] == second
    assert pay_order(first)  # paid after all: still honoured


def test_a_razorpay_failure_frees_the_use(auth_client, profile, fake_razorpay):
    make_promo(max_uses=1)
    fake_razorpay.fail_with = RazorpayError("down", status_code=503)

    assert error_code(checkout(auth_client()), 503) == "upstream_unavailable"

    assert not PromoHold.objects.exists()
    assert not BillingOrder.objects.exists()
    fake_razorpay.fail_with = None
    assert start_promo_order(paying_workspace())


def test_a_failure_while_checking_the_open_order_frees_the_use(auth_client, profile, fake_razorpay):
    make_promo()
    checkout(auth_client())
    fake_razorpay.fail_with = RazorpayError("down")

    assert error_code(checkout(auth_client()), 503) == "upstream_unavailable"
    assert not PromoHold.objects.exists()


def test_an_older_failure_does_not_free_a_newer_hold(workspace, profile):
    promo = make_promo()
    args = {
        "workspace": workspace,
        "plan": Plan.objects.get(slug="complete"),
        "list_price_paise": 199900,
        "buyer_state_code": "27",
    }
    with transaction.atomic():
        older = promo_codes.reserve(promo.code, **args)
        newer = promo_codes.reserve(promo.code, **args)

    promo_codes.release_hold(workspace, older)
    assert PromoHold.objects.filter(expires_at=newer.expires_at).exists()
    promo_codes.release_hold(workspace, newer)
    assert not PromoHold.objects.exists()


def _turn_off(promo, workspace=None):
    PromoCode.objects.filter(pk=promo.pk).update(is_active=False)


def _delete(promo, workspace=None):
    PromoCode.objects.filter(pk=promo.pk).delete()


def _expire(promo, workspace=None):
    PromoCode.objects.filter(pk=promo.pk).update(valid_until=timezone.now())


def _edit(promo, workspace=None):
    PromoCode.objects.filter(pk=promo.pk).update(percent_off=1)
    promo.plans.set(["seller"])


def _pay_otherwise(promo, workspace):
    _paid_order_only(workspace)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (_turn_off, "promo_code_invalid"),
        (_delete, "promo_code_invalid"),
        (_expire, "promo_code_expired"),
        (_edit, "promo_code_wrong_plan"),
        (_pay_otherwise, "promo_code_new_customers_only"),
    ],
)
def test_the_code_is_checked_again_after_razorpay_answered(
    auth_client, workspace, profile, fake_razorpay, monkeypatch, change, code
):
    promo = make_promo()
    create = fake_razorpay.create_order

    def create_order(**kwargs):
        change(promo, workspace)
        return create(**kwargs)

    monkeypatch.setattr(fake_razorpay, "create_order", create_order)

    assert error_code(checkout(auth_client())) == code
    assert not BillingOrder.objects.filter(status="created").exists()
    assert not PromoHold.objects.exists()


def test_an_incomplete_profile_and_a_missing_price_keep_their_own_errors(
    auth_client, workspace, settings
):
    make_promo()
    assert error_code(checkout(auth_client())) == "billing_profile_required"
    BillingProfile.objects.filter(workspace=workspace).update(**MAHARASHTRA_PROFILE)
    settings.RAZORPAY_PLAN_IDS = {}

    assert error_code(checkout(auth_client())) == "plan_unavailable"
    assert not PromoHold.objects.exists()


# --- Limits and holds -----------------------------------------------------------------------


def test_holds_count_until_they_expire_or_are_dropped(auth_client, workspace, profile):
    make_promo(max_uses=1)
    other = paying_workspace()
    start_promo_order(other)

    assert error_code(check(auth_client())) == "promo_code_used_up"
    assert error_code(checkout(auth_client())) == "promo_code_used_up"
    assert start_promo_order(other)  # its own hold never blocks it

    PromoHold.objects.update(expires_at=timezone.now())
    assert checkout(auth_client()).status_code == 200
    # Now this workspace holds the last use; choosing auto-pay instead frees it at once.
    with pytest.raises(promo_codes.PromoCodeUsedUp):
        start_promo_order(other)
    assert checkout(auth_client(), None, mode="autopay").status_code == 200
    assert start_promo_order(other)


def test_a_confirmed_use_counts_for_good(workspace, profile):
    make_promo(max_uses=1)
    pay_order(start_promo_order(workspace))

    with pytest.raises(promo_codes.PromoCodeUsedUp):
        start_promo_order(paying_workspace())


def test_one_code_per_workspace_ever(auth_client, workspace, profile):
    make_promo()
    make_promo("SECOND")
    pay_order(start_promo_order(workspace))
    Subscription.objects.filter(workspace=workspace).update(status="expired")

    for code in ("HELLO", "SECOND"):
        assert error_code(check(auth_client(), code)) == "promo_code_already_used"
        assert error_code(checkout(auth_client(), code)) == "promo_code_already_used"


# --- Payment --------------------------------------------------------------------------------


def test_paying_through_the_return_page_and_the_webhook_counts_once(
    auth_client, client, workspace, profile, fake_razorpay
):
    promo = make_promo()
    session = checkout(auth_client()).json()
    order_id = session["order_id"]
    fake_razorpay.pay_order(order_id, payment_id="pay_1")

    verified = auth_client().post(VERIFY, verify_body(order_id), format="json")
    event = order_paid_event(order_id, session["amount_paise"], payment_id="pay_1")
    hook = post_webhook(client, event)
    again = auth_client().post(VERIFY, verify_body(order_id), format="json")

    assert (verified.status_code, again.status_code) == (200, 200)
    assert hook.json() == {"status": "duplicate"}
    assert verified.json()["status"] == "active"
    assert verified.json()["plan"]["monthly_price_paise"] == 199900  # what the next month costs
    use = PromoRedemption.objects.get()
    order = BillingOrder.objects.get()
    assert (use.promo_code, use.workspace, use.billing_order, use.plan_id) == (
        promo,
        workspace,
        order,
        "complete",
    )
    assert (use.list_price_paise, use.discount_paise, use.amount_paise) == (199900, 29985, 169915)
    assert use.redeemed_at == order.paid_at
    assert not PromoHold.objects.exists()
    assert Invoice.objects.count() == 1


def test_the_webhook_compares_with_the_orders_own_amount(client, workspace, profile):
    make_promo()
    order_id = start_promo_order(workspace)
    set_monthly_charge("complete", 250000)  # the plan's price now has nothing to do with it

    full = post_webhook(client, order_paid_event(order_id, 199900), event_id="evt_1")
    right = post_webhook(client, order_paid_event(order_id, 169915), event_id="evt_2")

    assert (full.json()["status"], right.json()["status"]) == ("ignored", "processed")
    invoice = Invoice.objects.get()
    assert (invoice.list_price_paise, invoice.total_paise) == (199900, 169915)


@pytest.mark.parametrize(
    ("change", "warning"), [(_expire, "ended"), (_turn_off, "turned off"), (_edit, "")]
)
def test_a_payment_is_honoured_whatever_happened_to_the_code(
    workspace, profile, caplog, change, warning
):
    promo = make_promo()
    order_id = start_promo_order(workspace)
    change(promo)

    with caplog.at_level(logging.WARNING):
        assert pay_order(order_id)

    assert Subscription.objects.get(workspace=workspace).status == "active"
    assert PromoRedemption.objects.get().discount_paise == 29985
    assert Invoice.objects.get().discount_paise == 29985
    assert (warning in caplog.text) if warning else not caplog.records


def test_a_late_payment_may_go_one_past_the_limit(workspace, profile, caplog):
    promo = make_promo(max_uses=1)
    late = start_promo_order(workspace)
    PromoHold.objects.update(expires_at=timezone.now())
    pay_order(start_promo_order(paying_workspace()))

    assert pay_order(late)

    assert promo.redemptions.count() == 2
    assert "reached its limit" in caplog.text


def test_a_second_discounted_order_is_honoured_without_a_second_use(workspace, profile, caplog):
    make_promo()
    seller = start_promo_order(workspace, plan="seller")
    complete = start_promo_order(workspace, plan="complete")
    pay_order(seller)

    assert pay_order(complete)

    assert Subscription.objects.get(workspace=workspace).plan_id == "complete"
    assert PromoRedemption.objects.get().plan_id == "seller"
    assert Invoice.objects.filter(discount_paise__gt=0).count() == 2
    assert [order.order_id for order in promo_codes.paid_without_use()] == [complete]
    assert complete in caplog.text


def test_a_failing_use_record_never_stops_the_plan(workspace, profile, monkeypatch, caplog):
    make_promo()
    order_id = start_promo_order(workspace)

    def broken(**kwargs):
        with connection.cursor() as cursor:  # a real database error inside the transaction
            cursor.execute("INSERT INTO billing_invoicesequence VALUES (NULL, 1, now())")

    monkeypatch.setattr(PromoRedemption.objects, "create", broken)

    assert pay_order(order_id)
    assert Subscription.objects.get(workspace=workspace).status == "active"
    assert Invoice.objects.get().total_paise == 169915
    assert "Could not record the promo code use" in caplog.text


def test_paying_the_full_price_frees_the_hold_and_counts_nothing(workspace, profile):
    make_promo()
    full = start_promo_order(workspace, code="")
    start_promo_order(workspace)

    pay_order(full)

    assert not PromoHold.objects.exists()
    assert not PromoRedemption.objects.exists()


def test_renewing_costs_the_full_price(auth_client, workspace, profile):
    make_promo()
    pay_order(start_promo_order(workspace))
    end = Subscription.objects.get(workspace=workspace).current_period_end

    renewal = checkout(auth_client(), None).json()
    pay_order(renewal["order_id"])

    assert renewal["amount_paise"] == 199900
    subscription = Subscription.objects.get(workspace=workspace)
    assert subscription.current_period_end == end + timedelta(days=30)
    latest = Invoice.objects.get(payment_id=f"pay_{renewal['order_id']}")
    assert (latest.list_price_paise, latest.discount_paise, latest.promo_code) == (None, 0, "")


def test_uses_survive_deleting_the_workspace(workspace, profile):
    promo = make_promo()
    pay_order(start_promo_order(workspace))

    workspace.delete()

    use = PromoRedemption.objects.get(promo_code=promo)
    assert (use.workspace, use.billing_order) == (None, None)


# --- Roles, tenants and throttling ----------------------------------------------------------


@pytest.mark.parametrize("role", [Role.ADMIN, Role.AGENT, Role.VIEWER])
def test_only_the_owner_can_check_or_use_a_code(auth_client, profile, role):
    make_promo()

    assert error_code(check(auth_client(role)), 403) == "insufficient_role"
    assert error_code(checkout(auth_client(role)), 403) == "insufficient_role"


def test_other_workspaces_and_visitors_get_nothing(api_client, user, other_workspace):
    make_promo()

    assert check(api_client).status_code == 401
    assert error_code(check(make_api_client(user, other_workspace)), 404) == "workspace_not_found"


def test_a_workspace_cant_confirm_another_ones_discounted_order(
    auth_client, workspace, profile, fake_razorpay
):
    make_promo()
    order_id = start_promo_order(paying_workspace())
    fake_razorpay.pay_order(order_id, payment_id="pay_1")

    response = auth_client().post(VERIFY, verify_body(order_id), format="json")

    assert error_code(response, 400) == "payment_verification_failed"
    assert not PromoRedemption.objects.exists()


@pytest.fixture
def rates(monkeypatch):
    def use(**values):
        monkeypatch.setattr(
            SimpleRateThrottle, "THROTTLE_RATES", {**SimpleRateThrottle.THROTTLE_RATES, **values}
        )
        cache.clear()

    return use


@pytest.mark.parametrize("scope", ["promo_codes", "promo_codes_day"])
def test_checks_and_checkouts_with_a_code_share_a_throttle(auth_client, profile, rates, scope):
    rates(**{scope: "3/day"})
    make_promo()
    client = auth_client()

    statuses = [
        check(client, "WRONG").status_code,
        checkout(client, "WRONG").status_code,
        check(client).status_code,
        check(client).status_code,
        checkout(client).status_code,
    ]

    assert statuses == [409, 409, 200, 429, 429]
    assert error_code(check(client), 429) == "throttled"
    # Checking out without a code is never limited by it.
    assert [checkout(client, code).status_code for code in (None, "", " ")] == [200] * 3


def test_the_throttle_counts_per_user_and_per_workspace(user, workspace, rates):
    rates(promo_codes="2/day")
    second_owner = UserFactory()
    MembershipFactory(workspace=workspace, user=second_owner, role=Role.OWNER)
    second_workspace = WorkspaceFactory()
    MembershipFactory(workspace=second_workspace, user=user, role=Role.OWNER)
    for _ in range(2):
        check(make_api_client(user, workspace))

    assert check(make_api_client(second_owner, workspace)).status_code == 429
    assert check(make_api_client(user, second_workspace)).status_code == 429
    stranger = MembershipFactory(role=Role.OWNER)
    assert check(make_api_client(stranger.user, stranger.workspace)).status_code == 409


def test_the_real_throttle_rates():
    from config.settings import base

    configured = base.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    assert (configured["promo_codes"], configured["promo_codes_day"]) == ("10/min", "60/day")


def test_typed_codes_are_not_logged(auth_client, caplog):
    with caplog.at_level(logging.DEBUG, logger="apps"):
        check(auth_client(), "MY-GUESS")

    assert "MY-GUESS" not in caplog.text
