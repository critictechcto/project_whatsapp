"""Auto-pay checkouts (docs/contracts/billing-paid-trial.md): the first-month offer (add-on and
Razorpay offer mechanisms), confirmation by verify and webhooks, refunds, reconciliation,
cancelling in the offer month, the first full charge, and plan changes."""

from datetime import timedelta

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing import autopay, razorpay, services, tasks
from apps.billing.models import AutopayCheckout, Invoice, Subscription, TrialPurchase

from .helpers import (
    charge_prices_without_gst,
    make_razorpay_prepaid_active,
    post_webhook,
    set_monthly_charge,
    ts,
)
from .paid_trial_helpers import (
    COMPLETE_MONTHLY,
    HALF_COMPLETE,
    api,
    buy_trial,
    charge_payment,
    checkout_for,
    event_for,
    first_full_charge,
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
    """A business on its paid trial: ``(workspace, owner)``."""
    workspace, owner = new_business()
    buy_trial(workspace, fake_razorpay)
    return workspace, owner


def approve(fake, session, *, payment_id="pay_addon01", **kwargs):
    return fake.authenticate_subscription(
        session["subscription_id"], payment_id=payment_id, **kwargs
    )


def backdate(checkout, **delta):
    AutopayCheckout.objects.filter(pk=checkout.pk).update(
        created_at=timezone.now() - timedelta(**delta)
    )


# --- Checkout refusals ----------------------------------------------------------------------


def test_one_time_and_promo_codes_are_refused_for_plans(trialing):
    workspace, owner = trialing
    client = api(owner, workspace)
    one_time = client.post(
        "/api/v1/billing/subscription/checkout/",
        {"plan_id": "complete", "interval": "monthly", "payment_mode": "one_time"},
        format="json",
    )
    assert one_time.status_code == 400
    assert one_time.json()["error"]["code"] == "invalid"
    assert one_time.json()["error"]["details"]["payment_mode"] == ["Plans are paid by auto-pay."]

    promo = client.post(
        "/api/v1/billing/subscription/checkout/",
        {"plan_id": "complete", "interval": "monthly", "promo_code": "HELLO"},
        format="json",
    )
    assert promo.status_code == 400
    assert promo.json()["error"]["code"] == "promo_codes_unavailable"

    check = client.post("/api/v1/billing/promo-codes/check/", {"code": "HELLO"}, format="json")
    assert check.status_code == 400
    assert check.json()["error"]["code"] == "promo_codes_unavailable"


# --- Offer checkout -------------------------------------------------------------------------


def test_offer_checkout_creates_an_addon_subscription_starting_after_the_trial(
    trialing, fake_razorpay
):
    workspace, owner = trialing
    purchase = TrialPurchase.objects.get()
    response = api(owner, workspace).post(
        "/api/v1/billing/subscription/checkout/",
        {"plan_id": "complete", "interval": "monthly"},
        format="json",
    )
    assert response.status_code == 200, response.content
    session = response.json()
    first_period_end = (purchase.trial_ends_at + timedelta(days=30)).replace(microsecond=0)
    [call] = fake_razorpay.calls_to("create_subscription")
    assert call["start_at"] == int(first_period_end.timestamp())
    assert call["addons"] == [
        {"item": {"name": "First month at 50% off", "amount": HALF_COMPLETE, "currency": "INR"}}
    ]
    assert call["customer_notify"] is False
    assert call["offer_id"] is None
    terms = session["terms"]
    assert terms["amount_today_paise"] == HALF_COMPLETE
    assert terms["next_charge_paise"] == COMPLETE_MONTHLY
    assert terms["discount_percent"] == 50
    assert terms["interval"] == "monthly"
    assert terms["note"] is None
    assert "won't be charged again" in terms["cancel_hint"]
    assert "₹999.50 today for your first month (50% off)" in session["description"]
    assert "then ₹1,999 a month" in session["description"]
    checkout = checkout_for(session)
    assert checkout.mechanism == "addon"
    assert checkout.first_period_end == first_period_end
    assert checkout.trial_purchase == purchase
    assert (checkout.list_price_paise, checkout.first_charge_paise) == (
        COMPLETE_MONTHLY,
        HALF_COMPLETE,
    )
    # Nothing changes until the mandate is approved.
    assert subscription_row(workspace).status == "pending"


def test_annual_and_no_trial_get_the_full_price(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace, interval="annual")
    assert session["terms"]["discount_percent"] is None
    assert checkout_for(session).mechanism == "none"

    other, _ = new_business("No trial")
    session = start_plan(other)
    assert session["terms"]["discount_percent"] is None
    assert session["terms"]["amount_today_paise"] == COMPLETE_MONTHLY
    # Awaiting payment stays so (not "pending", which may send) until approval.
    assert subscription_row(other).status == "awaiting_payment"


def test_double_clicks_and_two_tabs_reuse_the_open_checkout(trialing, fake_razorpay):
    workspace, _ = trialing
    first = start_plan(workspace)
    second = start_plan(workspace)
    assert first["subscription_id"] == second["subscription_id"]
    assert len(fake_razorpay.calls_to("create_subscription")) == 1

    other_plan = start_plan(workspace, plan="seller")
    assert other_plan["subscription_id"] != first["subscription_id"]
    [cancelled] = fake_razorpay.calls_to("cancel_subscription")
    assert cancelled["subscription_id"] == first["subscription_id"]


def test_offer_id_mechanism_uses_the_razorpay_offer(settings, trialing, fake_razorpay):
    workspace, _ = trialing
    settings.BILLING_OFFER_MECHANISM = "offer_id"
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {"complete": "offer_half"}
    fake_razorpay.offer_first_amounts["offer_half"] = HALF_COMPLETE

    session = start_plan(workspace)

    [call] = fake_razorpay.calls_to("create_subscription")
    assert call["offer_id"] == "offer_half"
    assert call["start_at"] is None and call["addons"] == []
    checkout = checkout_for(session)
    assert (checkout.mechanism, checkout.razorpay_offer_id) == ("offer_id", "offer_half")


def test_offer_id_with_the_wrong_amount_is_refused(settings, trialing, fake_razorpay):
    workspace, _ = trialing
    settings.BILLING_OFFER_MECHANISM = "offer_id"
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {"complete": "offer_wrong"}
    fake_razorpay.offer_first_amounts["offer_wrong"] = 150_000

    with pytest.raises(services.BillingUnavailable):
        start_plan(workspace)
    [cancelled] = fake_razorpay.calls_to("cancel_subscription")
    assert cancelled["at_cycle_end"] is False
    assert not AutopayCheckout.objects.exists()


def test_offer_id_without_an_offer_for_the_plan_is_full_price(settings, trialing):
    workspace, owner = trialing
    settings.BILLING_OFFER_MECHANISM = "offer_id"
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {}
    assert start_plan(workspace)["terms"]["discount_percent"] is None
    plans = api(owner, workspace).get("/api/v1/billing/plans/").json()
    assert all(plan["first_month_offer"] is None for plan in plans)


def test_amounts_under_razorpays_minimum_have_no_offer(trialing):
    workspace, _ = trialing
    set_monthly_charge("complete", 150)
    assert start_plan(workspace)["terms"]["discount_percent"] is None


# --- Confirmation ---------------------------------------------------------------------------


def test_verify_confirms_the_offer_once_with_its_invoice(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session, customer_id="cust_upi1")

    response = verify(api(owner, workspace), session["subscription_id"], "pay_addon01")
    again = verify(api(owner, workspace), session["subscription_id"], "pay_addon01")

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["plan"]["id"], body["payment_mode"]) == (
        "active",
        "complete",
        "autopay",
    )
    assert again.json()["status"] == "active"
    checkout = checkout_for(session)
    subscription = subscription_row(workspace)
    assert checkout.status == "authenticated"
    assert checkout.first_payment_id == "pay_addon01"
    assert subscription.current_period_end == checkout.first_period_end
    assert subscription.razorpay_customer_id == "cust_upi1"
    assert parse_datetime(body["next_charge"]["at"]) == checkout.first_period_end
    assert body["next_charge"]["amount_paise"] == COMPLETE_MONTHLY
    assert body["offer_month"] == {"discount_percent": 50, "paid_paise": HALF_COMPLETE}
    assert body["scheduled_plan"] is None
    [invoice] = Invoice.objects.filter(workspace=workspace, payment_id="pay_addon01")
    assert (invoice.list_price_paise, invoice.discount_paise, invoice.total_paise) == (
        COMPLETE_MONTHLY,
        99_950,
        HALF_COMPLETE,
    )
    assert invoice.promo_code == ""
    assert invoice.description == "Complete plan, first month at 50% off"
    purchase = TrialPurchase.objects.get()
    assert purchase.offer_used_at is not None
    assert purchase.offer_checkout == checkout


def test_customer_id_null_for_cards_is_fine(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session)
    verify(api(owner, workspace), session["subscription_id"], "pay_addon01")
    assert subscription_row(workspace).razorpay_customer_id == ""


def test_bad_signature_or_another_workspaces_subscription_is_refused(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session)
    client = api(owner, workspace)
    bad = client.post(
        "/api/v1/billing/subscription/verify/",
        {
            "razorpay_payment_id": "pay_addon01",
            "razorpay_subscription_id": session["subscription_id"],
            "razorpay_signature": "f" * 64,
        },
        format="json",
    )
    assert bad.status_code == 400
    other, other_owner = new_business("Other")
    assert verify(api(other_owner, other), session["subscription_id"]).status_code == 400
    assert checkout_for(session).status == "created"


def test_authenticated_alone_never_grants_the_offer(trialing, fake_razorpay, client):
    workspace, owner = trialing
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    approve(fake_razorpay, session, paid=False)  # approved, invoice not paid yet

    response = post_webhook(client, event_for(fake_razorpay, "subscription.authenticated", sub_id))
    assert response.json() == {"status": "waiting"}
    assert verify(api(owner, workspace), sub_id).json()["status"] == "pending"
    assert checkout_for(session).status == "created"

    # The invoice is paid a moment later; the next event (or the reconcile task) confirms.
    fake_razorpay.invoices[sub_id][0].update(
        status="paid", amount_paid=HALF_COMPLETE, payment_id="pay_addon01"
    )
    again = post_webhook(
        client,
        event_for(fake_razorpay, "subscription.authenticated", sub_id),
        event_id="evt_again",
    )
    assert again.json() == {"status": "confirmed"}
    assert subscription_row(workspace).status == "active"


def test_webhook_and_verify_racing_confirm_once(trialing, fake_razorpay, client):
    workspace, owner = trialing
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    approve(fake_razorpay, session)

    first = post_webhook(client, event_for(fake_razorpay, "subscription.authenticated", sub_id))
    duplicate = post_webhook(
        client, event_for(fake_razorpay, "subscription.authenticated", sub_id), event_id="evt_x"
    )
    verified = verify(api(owner, workspace), sub_id)
    redelivered = post_webhook(
        client, event_for(fake_razorpay, "subscription.authenticated", sub_id)
    )

    assert first.json() == {"status": "confirmed"}
    assert duplicate.json() == {"status": "duplicate"}
    assert redelivered.json() == {"status": "duplicate"}
    assert verified.json()["status"] == "active"
    assert (
        Invoice.objects.filter(workspace=workspace).exclude(payment_id="pay_trial0001").count() == 1
    )


def test_a_wrong_first_payment_amount_is_not_granted(trialing, fake_razorpay, client):
    workspace, _owner = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session, amount=HALF_COMPLETE + 1)

    response = post_webhook(
        client, event_for(fake_razorpay, "subscription.authenticated", session["subscription_id"])
    )

    assert response.json() == {"status": "mismatch"}
    checkout = checkout_for(session)
    assert checkout.status == "created"
    assert "Not granted" in checkout.problem
    assert checkout.problem.startswith("Mismatch:")
    assert subscription_row(workspace).status == "pending"
    assert TrialPurchase.objects.get().offer_used_at is None
    # The reconcile task leaves it for the owner (no refund, no grant).
    backdate(checkout, hours=1)
    # (Its mandate is cancelled: here by the sweep, since on_commit callbacks don't run.)
    assert tasks.reconcile_autopay_checkouts() == {
        "confirmed": 0,
        "refunded": 0,
        "abandoned": 0,
        "cancelled": 1,
        "trial_refunds": 0,
        "stray_refunds": 0,
    }
    assert not fake_razorpay.calls_to("refund_payment")


def test_an_uncaptured_payment_is_not_enough(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session)
    fake_razorpay.payment_by_id["pay_addon01"]["status"] = "authorized"
    verify(api(owner, workspace), session["subscription_id"])
    assert checkout_for(session).status == "created"


def test_a_late_approval_after_the_offer_window_is_honoured(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    TrialPurchase.objects.update(offer_ends_at=timezone.now() - timedelta(minutes=1))
    entity = approve(fake_razorpay, session)
    assert autopay.confirm(checkout_for(session), entity) == "confirmed"
    assert subscription_row(workspace).status == "active"


def test_a_second_offer_payment_is_refunded(trialing, fake_razorpay):
    workspace, _ = trialing
    first = start_plan(workspace)
    entity = approve(fake_razorpay, first, payment_id="pay_first")
    autopay.confirm(checkout_for(first), entity)
    # A stale second offer checkout of the same workspace (created before the first was used).
    stale = AutopayCheckout.objects.create(
        workspace=workspace,
        razorpay_subscription_id="sub_stale",
        plan_id="seller",
        interval="monthly",
        list_price_paise=149_900,
        discount_percent=50,
        first_charge_paise=74_950,
        recurring_charge_paise=149_900,
        first_period_end=timezone.now() + timedelta(days=40),
        mechanism="addon",
        trial_purchase=TrialPurchase.objects.get(),
    )
    fake_razorpay.subscriptions["sub_stale"] = {"id": "sub_stale", "status": "created"}
    fake_razorpay.invoices["sub_stale"] = [
        {"id": "inv_stale", "status": "issued", "amount": 74_950, "created_at": 1}
    ]
    entity = fake_razorpay.authenticate_subscription("sub_stale", payment_id="pay_stale")

    assert autopay.confirm(stale, entity) == "superseded"
    backdate(stale, hours=1)
    assert tasks.reconcile_autopay_checkouts()["refunded"] == 1
    stale.refresh_from_db()
    assert stale.status == "refunded"
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert (refund["payment_id"], refund["amount"]) == ("pay_stale", 74_950)
    assert subscription_row(workspace).razorpay_subscription_id == first["subscription_id"]
    assert tasks.reconcile_autopay_checkouts()["refunded"] == 0


def test_a_superseded_tab_that_was_paid_is_refunded(trialing, fake_razorpay):
    workspace, _ = trialing
    tab_a = start_plan(workspace)
    tab_b = start_plan(workspace, plan="seller")
    entity = approve(fake_razorpay, tab_a, payment_id="pay_tab_a")

    assert autopay.confirm(checkout_for(tab_a), entity) == "superseded"
    tasks.refund_autopay_checkout(str(checkout_for(tab_a).pk), "superseded")

    assert checkout_for(tab_a).status == "refunded"
    assert subscription_row(workspace).razorpay_subscription_id == tab_b["subscription_id"]
    assert TrialPurchase.objects.get().offer_used_at is None


# --- Reconcile ------------------------------------------------------------------------------


def test_reconcile_confirms_an_approved_checkout_whose_webhook_was_lost(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session)
    checkout = checkout_for(session)
    assert tasks.reconcile_autopay_checkouts()["confirmed"] == 0  # too recent
    backdate(checkout, minutes=31)
    assert tasks.reconcile_autopay_checkouts()["confirmed"] == 1
    assert subscription_row(workspace).status == "active"


def test_captured_but_mandate_not_valid_is_refunded(
    trialing, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, _ = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session, status="created", paid=False, payment_id="pay_orphan")
    checkout = checkout_for(session)
    backdate(checkout, minutes=45)
    fake_razorpay.payment_by_id["pay_orphan"]["created_at"] -= 61 * 60

    with django_capture_on_commit_callbacks(execute=True):
        counts = tasks.reconcile_autopay_checkouts()

    assert counts["refunded"] == 1
    checkout.refresh_from_db()
    assert (checkout.status, checkout.first_payment_id) == ("refunded", "pay_orphan")
    [refund] = fake_razorpay.calls_to("refund_payment")
    assert refund["amount"] == HALF_COMPLETE
    assert refund["notes"]["reason"] == "mandate_not_valid"
    subscription = subscription_row(workspace)
    assert subscription.status == "trialing"  # back from pending
    assert subscription.razorpay_subscription_id is None
    assert fake_razorpay.subscriptions[session["subscription_id"]]["status"] == "cancelled"
    assert tasks.reconcile_autopay_checkouts()["refunded"] == 0
    assert len(fake_razorpay.calls_to("refund_payment")) == 1


def test_a_cancelled_subscription_with_a_captured_payment_is_refunded(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    approve(fake_razorpay, session, status="cancelled", paid=True, payment_id="pay_x")
    backdate(checkout_for(session), hours=2)
    assert tasks.reconcile_autopay_checkouts()["refunded"] == 1


def test_an_abandoned_checkout_is_closed_after_a_day(
    trialing, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, _ = trialing
    session = start_plan(workspace)
    checkout = checkout_for(session)
    backdate(checkout, hours=2)
    assert tasks.reconcile_autopay_checkouts()["abandoned"] == 0
    backdate(checkout, hours=25)
    with django_capture_on_commit_callbacks(execute=True):
        assert tasks.reconcile_autopay_checkouts()["abandoned"] == 1
    checkout.refresh_from_db()
    assert checkout.status == "abandoned"
    assert subscription_row(workspace).status == "trialing"
    assert fake_razorpay.subscriptions[session["subscription_id"]]["status"] == "cancelled"
    # The offer is still there for a new checkout.
    assert start_plan(workspace)["terms"]["discount_percent"] == 50


def test_reconcile_survives_razorpay_being_down(trialing, fake_razorpay):
    workspace, _ = trialing
    session = start_plan(workspace)
    backdate(checkout_for(session), hours=30)
    fake_razorpay.fail_with = razorpay.RazorpayError("down", status_code=503)
    assert tasks.reconcile_autopay_checkouts()["abandoned"] == 0
    assert checkout_for(session).status == "created"


# --- Offer month: cancel, first full charge -------------------------------------------------


@pytest.fixture
def in_offer_month(trialing, fake_razorpay):
    workspace, owner = trialing
    session = start_plan(workspace)
    entity = approve(fake_razorpay, session)
    autopay.confirm(checkout_for(session), entity)
    return workspace, owner, session["subscription_id"]


def test_cancel_in_the_offer_month_cancels_at_razorpay_now_and_keeps_access(
    in_offer_month, fake_razorpay, client
):
    workspace, owner, sub_id = in_offer_month
    response = api(owner, workspace).post(
        "/api/v1/billing/subscription/cancel/", {"at_period_end": True}, format="json"
    )
    body = response.json()
    assert (body["status"], body["cancel_at_period_end"]) == ("active", True)
    assert body["next_charge"] is None
    [call] = fake_razorpay.calls_to("cancel_subscription")
    assert (call["subscription_id"], call["at_cycle_end"]) == (sub_id, False)

    # Razorpay's cancelled webhook arrives at once: access must not end early.
    cancelled = post_webhook(client, event_for(fake_razorpay, "subscription.cancelled", sub_id))
    assert cancelled.json() == {"status": "processed"}
    subscription = subscription_row(workspace)
    assert (subscription.status, subscription.cancel_at_period_end) == ("active", True)

    period_end = subscription.current_period_end
    assert autopay.end_cancelled_autopay(now=period_end - timedelta(hours=1))["cancelled"] == 0
    assert autopay.end_cancelled_autopay(now=period_end + timedelta(minutes=1))["cancelled"] == 1
    assert subscription_row(workspace).status == "cancelled"


def test_cancel_after_the_offer_month_cancels_at_cycle_end(in_offer_month, fake_razorpay):
    workspace, _owner, sub_id = in_offer_month
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).update(
        first_period_end=timezone.now() - timedelta(days=1)
    )
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    [call] = fake_razorpay.calls_to("cancel_subscription")
    assert call["at_cycle_end"] is True


@pytest.mark.parametrize("order", ["activated_first", "charged_first"])
def test_first_full_charge_moves_the_period_with_no_gap_and_one_invoice_each(
    in_offer_month, fake_razorpay, client, order
):
    workspace, _, sub_id = in_offer_month
    offer_end = subscription_row(workspace).current_period_end
    payment_id = first_full_charge(fake_razorpay, sub_id, start=offer_end)
    activated = event_for(fake_razorpay, "subscription.activated", sub_id)
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        sub_id,
        payment=charge_payment(payment_id, COMPLETE_MONTHLY, sub_id),
    )
    events = [("evt_act", activated), ("evt_chg", charged)]
    if order == "charged_first":
        events.reverse()
    for event_id, body in events:
        assert post_webhook(client, body, event_id=event_id).status_code == 200
    for event_id, body in events:  # Razorpay redelivers both
        assert post_webhook(client, body, event_id=event_id).json() == {"status": "duplicate"}
    assert (
        post_webhook(client, charged, event_id="evt_chg_other_id").json()["status"] == "processed"
    )

    subscription = subscription_row(workspace)
    assert subscription.status == "active"
    assert subscription.current_period_start == offer_end
    assert subscription.current_period_end == offer_end + timedelta(days=30)
    assert autopay.offer_month(subscription, now=offer_end + timedelta(minutes=1)) is None
    paid = Invoice.objects.filter(workspace=workspace).exclude(payment_id="pay_trial0001")
    assert sorted(paid.values_list("payment_id", "total_paise")) == [
        ("pay_addon01", HALF_COMPLETE),
        (payment_id, COMPLETE_MONTHLY),
    ]
    full = paid.get(payment_id=payment_id)
    assert full.period_start == offer_end
    assert full.discount_paise == 0


def test_authenticated_redelivered_in_the_offer_month_keeps_our_period(
    in_offer_month, fake_razorpay, client
):
    workspace, _, sub_id = in_offer_month
    before = subscription_row(workspace)
    # Razorpay's entity has null current_start/current_end during the offer month.
    post_webhook(
        client,
        event_for(fake_razorpay, "subscription.activated", sub_id, status="authenticated"),
        event_id="evt_null_period",
    )
    after = subscription_row(workspace)
    assert (after.current_period_start, after.current_period_end) == (
        before.current_period_start,
        before.current_period_end,
    )


def test_first_charge_upcoming_email(in_offer_month, django_capture_on_commit_callbacks):
    from django.core import mail

    from apps.billing import trial

    workspace, _, _ = in_offer_month
    period_end = subscription_row(workspace).current_period_end
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=period_end - timedelta(days=2)) == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert trial.send_trial_emails(now=period_end - timedelta(days=1)) == 0
    message = mail.outbox[-1]
    assert "₹1,999 will be charged on" in message.subject
    assert "discounted first month" in message.body


# --- offer_id confirmation ------------------------------------------------------------------


def test_offer_id_is_confirmed_by_the_first_charge(settings, trialing, fake_razorpay, client):
    workspace, _ = trialing
    settings.BILLING_OFFER_MECHANISM = "offer_id"
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {"complete": "offer_half"}
    fake_razorpay.offer_first_amounts["offer_half"] = HALF_COMPLETE
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.subscriptions[sub_id].update(
        status="active", current_start=ts(now), current_end=ts(now + timedelta(days=31))
    )
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        sub_id,
        payment=charge_payment("pay_offer1", HALF_COMPLETE, sub_id),
    )

    response = post_webhook(client, charged)
    duplicate = post_webhook(client, charged, event_id="evt_dup")

    assert response.json() == {"status": "processed"}
    assert duplicate.json() == {"status": "processed"}
    invoice = Invoice.objects.get(payment_id="pay_offer1")
    assert (invoice.discount_paise, invoice.total_paise) == (99_950, HALF_COMPLETE)
    assert Invoice.objects.filter(payment_id="pay_offer1").count() == 1
    assert checkout_for(session).status == "authenticated"


def test_offer_id_charge_of_another_amount_is_not_granted(
    settings, trialing, fake_razorpay, client
):
    workspace, _ = trialing
    settings.BILLING_OFFER_MECHANISM = "offer_id"
    settings.RAZORPAY_FIRST_MONTH_OFFER_IDS = {"complete": "offer_half"}
    session = start_plan(workspace)  # the fake shows no amount before approval
    sub_id = session["subscription_id"]
    fake_razorpay.subscriptions[sub_id]["status"] = "active"
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        sub_id,
        payment=charge_payment("pay_offer1", COMPLETE_MONTHLY, sub_id),
    )
    assert post_webhook(client, charged).json() == {"status": "mismatch"}
    assert subscription_row(workspace).status == "pending"
    assert not Invoice.objects.filter(payment_id="pay_offer1").exists()


# --- Full price -----------------------------------------------------------------------------


def test_full_price_checkout_confirms_through_the_usual_flow(fake_razorpay, client):
    workspace, owner = new_business()
    session = start_plan(workspace, interval="annual")
    sub_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.authenticate_subscription(sub_id, status="active")
    fake_razorpay.subscriptions[sub_id].update(
        current_start=ts(now), current_end=ts(now + timedelta(days=365))
    )
    body = verify(api(owner, workspace), sub_id).json()
    assert (body["status"], body["interval"], body["can_send"]) == ("active", "annual", True)
    assert checkout_for(session).status == "authenticated"
    # The first cycle's captured payment is what grants it.
    assert checkout_for(session).first_payment_id == "pay_auth000001"


# --- Plan changes ---------------------------------------------------------------------------


def test_a_renewing_plan_must_be_cancelled_before_changing(in_offer_month):
    workspace, owner, _ = in_offer_month
    response = api(owner, workspace).post(
        "/api/v1/billing/subscription/checkout/",
        {"plan_id": "seller", "interval": "monthly"},
        format="json",
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "subscription_active"
    assert error["message"].startswith("To change your plan, first cancel your current plan")
    assert "then your new plan starts with no gap" in error["message"]


@pytest.mark.parametrize(
    "plan, interval", [("complete", "annual"), ("seller", "monthly"), ("marketer", "annual")]
)
def test_change_during_the_offer_month_starts_at_its_end_at_full_price(
    in_offer_month, fake_razorpay, client, plan, interval
):
    workspace, owner, old_id = in_offer_month
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    offer_end = subscription_row(workspace).current_period_end

    session = start_plan(workspace, plan=plan, interval=interval)

    new_id = session["subscription_id"]
    call = fake_razorpay.calls_to("create_subscription")[-1]
    assert call["start_at"] == int(offer_end.timestamp())
    assert call["addons"] == [] and call["offer_id"] is None
    terms = session["terms"]
    assert terms["amount_today_paise"] == 0
    assert terms["discount_percent"] is None
    assert terms["note"] == autopay.MANDATE_CHECK_NOTE
    assert terms["next_charge_at"] == offer_end
    change = checkout_for(session)
    assert (change.starts_at, change.replaces_razorpay_subscription_id) == (offer_end, old_id)
    # The current plan is untouched until the change starts.
    subscription = subscription_row(workspace)
    assert (subscription.razorpay_subscription_id, subscription.plan_id) == (old_id, "complete")

    fake_razorpay.authenticate_subscription(new_id)  # no invoice: nothing charged today
    assert verify(api(owner, workspace), new_id).json()["plan"]["id"] == "complete"
    assert checkout_for(session).status == "authenticated"
    assert subscription_row(workspace).razorpay_subscription_id == old_id
    body = api(owner, workspace).get("/api/v1/billing/subscription/").json()
    assert parse_datetime(body["next_charge"]["at"]) == offer_end
    assert body["next_charge"]["amount_paise"] == change.recurring_charge_paise
    assert body["scheduled_plan"]["plan_id"] == plan
    assert body["scheduled_plan"]["interval"] == interval
    assert parse_datetime(body["scheduled_plan"]["starts_at"]) == offer_end
    assert body["offer_month"] == {"discount_percent": 50, "paid_paise": HALF_COMPLETE}

    # The old subscription's cancelled webhook doesn't end access.
    post_webhook(client, event_for(fake_razorpay, "subscription.cancelled", old_id), event_id="c1")
    assert subscription_row(workspace).status == "active"

    # At the old period end the new plan takes over, with no gap, once its first charge is
    # captured (Razorpay charges it at start_at).
    counts = autopay.end_cancelled_autopay(now=offer_end - timedelta(minutes=5))
    assert not any(counts.values()), counts
    fake_razorpay.subscriptions[new_id].update(
        status="active",
        paid_count=1,
        current_start=ts(offer_end),
        current_end=ts(offer_end + timedelta(days=365 if interval == "annual" else 30)),
    )
    assert autopay.end_cancelled_autopay(now=offer_end + timedelta(minutes=1))["changed"] == 1
    subscription = subscription_row(workspace)
    assert (subscription.plan_id, subscription.interval) == (plan, interval)
    assert subscription.razorpay_subscription_id == new_id
    assert (subscription.status, subscription.cancel_at_period_end) == ("active", False)
    assert subscription.current_period_start == offer_end
    # No second discount.
    assert TrialPurchase.objects.get().offer_checkout.razorpay_subscription_id == old_id
    # A late cancelled webhook of the old one is ignored now.
    late = post_webhook(
        client, event_for(fake_razorpay, "subscription.cancelled", old_id), event_id="c2"
    )
    assert late.json() == {"status": "unknown_subscription"}
    assert subscription_row(workspace).status == "active"


def test_the_first_charge_of_a_change_takes_over_before_the_hourly_task(
    in_offer_month, fake_razorpay, client
):
    workspace, _owner, _old_id = in_offer_month
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    offer_end = subscription_row(workspace).current_period_end
    session = start_plan(workspace, interval="annual")
    new_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id)
    post_webhook(
        client, event_for(fake_razorpay, "subscription.authenticated", new_id), event_id="a1"
    )
    assert checkout_for(session).status == "authenticated"

    # Razorpay charges it at its start (here: its start has just come).
    offer_end = timezone.now().replace(microsecond=0) - timedelta(minutes=1)
    AutopayCheckout.objects.filter(razorpay_subscription_id=new_id).update(starts_at=offer_end)
    fake_razorpay.subscriptions[new_id].update(
        status="active",
        current_start=ts(offer_end),
        current_end=ts(offer_end + timedelta(days=365)),
    )
    charged = event_for(
        fake_razorpay,
        "subscription.charged",
        new_id,
        payment=charge_payment("pay_annual1", 1_999_000, new_id),
    )
    assert post_webhook(client, charged, event_id="ch1").json() == {"status": "processed"}
    assert post_webhook(client, charged, event_id="ch1").json() == {"status": "duplicate"}

    subscription = subscription_row(workspace)
    assert (subscription.razorpay_subscription_id, subscription.interval) == (new_id, "annual")
    assert subscription.current_period_start == offer_end
    assert subscription.current_period_end == offer_end + timedelta(days=365)
    assert Invoice.objects.filter(payment_id="pay_annual1").count() == 1
    assert autopay.end_cancelled_autopay(now=offer_end + timedelta(hours=1))["changed"] == 0


def test_two_tabs_of_a_change_keep_one(in_offer_month, fake_razorpay):
    workspace, _, _ = in_offer_month
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    first = start_plan(workspace, plan="seller")
    again = start_plan(workspace, plan="seller")
    other = start_plan(workspace, plan="marketer")
    assert first["subscription_id"] == again["subscription_id"]
    assert checkout_for(first).status == "abandoned"
    assert checkout_for(other).status == "created"

    # Approving one change cancels an earlier approved one.
    fake_razorpay.authenticate_subscription(other["subscription_id"])
    autopay.confirm(checkout_for(other), fake_razorpay.subscriptions[other["subscription_id"]])
    later_tab = start_plan(workspace, plan="complete", interval="annual")
    fake_razorpay.authenticate_subscription(later_tab["subscription_id"])
    autopay.confirm(
        checkout_for(later_tab), fake_razorpay.subscriptions[later_tab["subscription_id"]]
    )
    assert checkout_for(other).status == "abandoned"
    assert autopay.pending_change(workspace) == checkout_for(later_tab)


def test_cancelling_again_drops_a_waiting_change(in_offer_month, fake_razorpay):
    workspace, _, _ = in_offer_month
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    session = start_plan(workspace, plan="seller")
    fake_razorpay.authenticate_subscription(session["subscription_id"])
    autopay.confirm(checkout_for(session), fake_razorpay.subscriptions[session["subscription_id"]])

    services.cancel_subscription(workspace=workspace, at_period_end=True)

    assert checkout_for(session).status == "abandoned"
    assert fake_razorpay.subscriptions[session["subscription_id"]]["status"] == "cancelled"
    assert autopay.pending_change(workspace) is None


def test_a_full_price_plan_can_change_after_cancel(fake_razorpay, client):
    workspace, owner = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    now = timezone.now()
    fake_razorpay.authenticate_subscription(sub_id, status="active")
    fake_razorpay.subscriptions[sub_id].update(
        current_start=ts(now), current_end=ts(now + timedelta(days=30))
    )
    verify(api(owner, workspace), sub_id)
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    assert fake_razorpay.calls_to("cancel_subscription")[-1]["at_cycle_end"] is True
    period_end = subscription_row(workspace).current_period_end

    change = start_plan(workspace, interval="annual")

    assert fake_razorpay.calls_to("create_subscription")[-1]["start_at"] == int(
        period_end.timestamp()
    )
    assert change["terms"]["amount_today_paise"] == 0


def test_a_prepaid_plan_moves_to_autopay_at_its_end(fake_razorpay):
    workspace, owner = new_business()
    subscription = make_razorpay_prepaid_active(workspace, days_left=10)
    session = start_plan(workspace, plan="seller")
    new_id = session["subscription_id"]
    assert checkout_for(session).starts_at == subscription.current_period_end.replace(microsecond=0)
    fake_razorpay.authenticate_subscription(new_id)
    verify(api(owner, workspace), new_id)

    after_end = subscription.current_period_end + timedelta(minutes=1)
    assert services.expire_prepaid(now=after_end) == 0  # handed over instead
    fake_razorpay.subscriptions[new_id].update(status="active", paid_count=1)  # charged
    assert autopay.end_cancelled_autopay(now=after_end)["changed"] == 1
    subscription = subscription_row(workspace)
    assert (subscription.plan_id, subscription.prepaid, subscription.status) == (
        "seller",
        False,
        "active",
    )


def test_a_change_ended_at_razorpay_before_it_started_is_dropped(
    in_offer_month, fake_razorpay, client
):
    workspace, _, _ = in_offer_month
    services.cancel_subscription(workspace=workspace, at_period_end=True)
    session = start_plan(workspace, plan="seller")
    new_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id)
    autopay.confirm(checkout_for(session), fake_razorpay.subscriptions[new_id])
    response = post_webhook(
        client, event_for(fake_razorpay, "subscription.cancelled", new_id), event_id="x1"
    )
    assert response.json() == {"status": "processed"}
    assert checkout_for(session).status == "abandoned"
    assert subscription_row(workspace).plan_id == "complete"


# --- Existing rows --------------------------------------------------------------------------


def test_legacy_autopay_rows_without_a_checkout_keep_the_old_flow(fake_razorpay, client):
    from .helpers import make_active, subscription_event

    workspace, _ = new_business()
    make_active(workspace, razorpay_id="sub_legacy")
    Subscription.objects.filter(workspace=workspace).update(provider="razorpay")
    now = timezone.now()
    body = subscription_event(
        "subscription.charged",
        "sub_legacy",
        plan_id="plan_test_complete_monthly",
        current_start=ts(now),
        current_end=ts(now + timedelta(days=30)),
        payment=charge_payment("pay_legacy", COMPLETE_MONTHLY, "sub_legacy"),
    )
    assert post_webhook(client, body).json() == {"status": "processed"}
    assert Invoice.objects.filter(payment_id="pay_legacy").exists()
    assert subscription_row(workspace).status == "active"
