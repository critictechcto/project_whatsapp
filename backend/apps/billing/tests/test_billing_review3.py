"""Third review (HIGH 1-2, MEDIUM 3, LOW 5-13): each test failed before its fix, unless its
docstring says it guards behaviour that already held."""

import importlib
from datetime import timedelta

import pytest
from django.contrib.admin.sites import site
from django.utils import timezone

from apps.billing import autopay, services, tasks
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
    new_business,
    start_plan,
    subscription_row,
    verify,
)

pytestmark = pytest.mark.django_db

GRACE = timedelta(days=4)


@pytest.fixture(autouse=True)
def _paid_trial(settings):
    settings.BILLING_NEW_SUBSCRIPTION_STATUS = "awaiting_payment"
    settings.BILLING_OFFER_MECHANISM = "addon"
    charge_prices_without_gst(settings)


def legacy(workspace, *, ended_ago=None, razorpay_id=None, paid=True, **fields):
    """An activated auto-pay plan. With ``ended_ago`` its paid period ended that long ago (a
    renewal is due); otherwise 25 paid days are left."""
    subscription = make_active(
        workspace, razorpay_id=razorpay_id or f"sub_l_{workspace.pk.hex[:8]}"
    )
    updates = {"provider": "razorpay", **fields}
    if ended_ago is not None:
        end = timezone.now() - ended_ago
        updates.update(current_period_start=end - timedelta(days=30), current_period_end=end)
    Subscription.objects.filter(pk=subscription.pk).update(**updates)
    subscription.refresh_from_db()
    if paid:
        services.create_paid_invoice(
            subscription=subscription,
            payment_id=f"pay_p_{workspace.pk.hex[:8]}",
            issued_at=subscription.current_period_start,
            period_start=subscription.current_period_start,
            period_end=subscription.current_period_end,
            amount_paid_paise=COMPLETE_MONTHLY,
        )
    return subscription


def event(name, sub_id, *, created_at=None, payment=None, **entity):
    body = subscription_event(
        name,
        sub_id,
        plan_id="plan_test_complete_monthly",
        status=entity.pop("status", name.rsplit(".", 1)[-1]),
        current_start=entity.pop("current_start", None),
        current_end=entity.pop("current_end", None),
        payment=payment,
    )
    body["payload"]["subscription"]["entity"].update(entity)
    if created_at is not None:
        body["created_at"] = ts(created_at)
    return body


def charged(sub_id, payment_id, start, *, days=30, amount=COMPLETE_MONTHLY, **payment_fields):
    payment = charge_payment(payment_id, amount, sub_id)
    payment.update(payment_fields)
    return event(
        "subscription.charged",
        sub_id,
        status="active",
        paid_count=2,
        current_start=ts(start),
        current_end=ts(start + timedelta(days=days)),
        payment=payment,
    )


# --- HIGH 1: a late, redelivered failure never takes away a paid period -----------------------


def test_a_redelivered_failure_after_a_successful_retry_keeps_the_paid_period(client):
    workspace, _ = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(hours=1))
    sub_id = subscription.razorpay_subscription_id
    failed_at = timezone.now() - timedelta(minutes=50)
    pending = event("subscription.pending", sub_id, created_at=failed_at)
    post_webhook(client, pending, event_id="p1")
    assert subscription_row(workspace).status == "pending"

    start = timezone.now().replace(microsecond=0)
    post_webhook(client, charged(sub_id, "pay_retry_ok", start), event_id="c1")
    assert subscription_row(workspace).status == "active"

    # The earlier failures are redelivered with new event ids.
    post_webhook(client, pending, event_id="p1-again")
    post_webhook(
        client, event("subscription.halted", sub_id, created_at=failed_at), event_id="h1-late"
    )

    row = subscription_row(workspace)
    assert (row.status, row.payment_grace_ends_at) == ("active", None)
    assert row.current_period_end == start + timedelta(days=30)


def test_a_failure_for_a_paid_running_period_is_ignored(client):
    workspace, _ = new_business()
    subscription = legacy(workspace)  # 25 paid days left, not cancelled
    post_webhook(client, event("subscription.halted", subscription.razorpay_subscription_id))
    assert subscription_row(workspace).status == "active"


# --- LOW 8: the grace counts from the period end (or the failure), never from processing ------


def test_a_late_failure_webhook_gets_its_grace_from_the_period_end(client):
    workspace, _ = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(days=2))
    period_end = subscription.current_period_end
    post_webhook(
        client,
        event(
            "subscription.pending",
            subscription.razorpay_subscription_id,
            created_at=period_end - timedelta(hours=1),
        ),
    )
    row = subscription_row(workspace)
    assert row.status == "pending"
    assert row.payment_grace_ends_at == period_end + GRACE


# --- HIGH 2: an hourly safety net when failure webhooks never come ----------------------------


def test_the_safety_net_starts_the_grace_from_the_period_end(fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(hours=3))
    sub_id = subscription.razorpay_subscription_id
    fake_razorpay.subscriptions[sub_id] = {"id": sub_id, "status": "pending", "paid_count": 1}
    fake_razorpay.invoices[sub_id] = []

    autopay.end_cancelled_autopay()

    row = subscription_row(workspace)
    assert row.status == "pending"
    assert row.payment_grace_ends_at == subscription.current_period_end + GRACE
    autopay.end_cancelled_autopay(now=row.payment_grace_ends_at + timedelta(minutes=1))
    assert subscription_row(workspace).status == "halted"


def test_the_safety_net_records_a_newer_paid_cycle(fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(hours=3))
    sub_id = subscription.razorpay_subscription_id
    start = subscription.current_period_end
    fake_razorpay.subscriptions[sub_id] = {
        "id": sub_id,
        "status": "active",
        "plan_id": "plan_test_complete_monthly",
        "paid_count": 2,
        "current_start": ts(start),
        "current_end": ts(start + timedelta(days=30)),
    }
    fake_razorpay.invoices[sub_id] = [
        {
            "id": "inv_renewal",
            "status": "paid",
            "amount": COMPLETE_MONTHLY,
            "amount_paid": COMPLETE_MONTHLY,
            "payment_id": "pay_renewal",
            "paid_at": ts(start),
            "created_at": ts(start),
        }
    ]
    fake_razorpay.payment_by_id["pay_renewal"] = {
        "id": "pay_renewal",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }

    autopay.end_cancelled_autopay()

    row = subscription_row(workspace)
    assert row.status == "active"
    assert row.current_period_end == (start + timedelta(days=30)).replace(microsecond=0)
    assert Invoice.objects.filter(payment_id="pay_renewal").count() == 1
    autopay.end_cancelled_autopay()
    assert Invoice.objects.filter(payment_id="pay_renewal").count() == 1


def test_the_safety_net_covers_an_offer_month_whose_full_charge_never_came(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])
    autopay.confirm(checkout_for(session), entity)
    offer_end = subscription_row(workspace).current_period_end

    autopay.end_cancelled_autopay(now=offer_end + timedelta(hours=3))

    row = subscription_row(workspace)
    assert row.status == "pending"
    assert row.payment_grace_ends_at == offer_end + GRACE


def test_the_ended_loop_treats_halted_past_the_period_end_as_ended(fake_razorpay):
    workspace, _ = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(hours=1), cancel_at_period_end=True)
    sub_id = subscription.razorpay_subscription_id
    fake_razorpay.subscriptions[sub_id] = {"id": sub_id, "status": "halted"}
    autopay.end_cancelled_autopay()
    assert subscription_row(workspace).status == "cancelled"


def test_paused_doesnt_extend_anything(client):
    """Guard (held before): a paused subscription gets nothing more."""
    workspace, _ = new_business()
    subscription = legacy(workspace)
    before = subscription.current_period_end
    post_webhook(
        client,
        event(
            "subscription.paused",
            subscription.razorpay_subscription_id,
            current_end=ts(before + timedelta(days=60)),
        ),
    )
    row = subscription_row(workspace)
    assert (row.status, row.current_period_end) == ("active", before)


def test_the_backfill_gives_existing_retries_a_grace_once():
    migration = importlib.import_module("apps.billing.migrations.0017_backfill_payment_grace")
    retrying, _ = new_business("Retrying")
    legacy(retrying, ended_ago=timedelta(hours=5), status="pending")
    in_checkout, _ = new_business("In checkout")
    services.get_subscription(in_checkout)
    Subscription.objects.filter(workspace=in_checkout).update(
        status="pending", razorpay_subscription_id="sub_open", activated_at=None
    )

    from django.apps import apps as django_apps

    migration.backfill(django_apps, None)
    first = subscription_row(retrying).payment_grace_ends_at
    migration.backfill(django_apps, None)

    assert first is not None
    assert subscription_row(retrying).payment_grace_ends_at == first
    assert subscription_row(in_checkout).payment_grace_ends_at is None


# --- MEDIUM 3: a checkout during a retry keeps the retrying mandate until it is paid ----------


@pytest.fixture
def retrying(client):
    workspace, owner = new_business()
    subscription = legacy(workspace, ended_ago=timedelta(hours=1))
    post_webhook(
        client, event("subscription.pending", subscription.razorpay_subscription_id), event_id="p"
    )
    return workspace, owner, subscription.razorpay_subscription_id


def test_a_checkout_during_a_retry_keeps_the_retrying_mandate(
    retrying, fake_razorpay, django_capture_on_commit_callbacks
):
    workspace, owner, old_id = retrying
    session = start_plan(workspace, plan="seller")

    assert not [
        c for c in fake_razorpay.calls_to("cancel_subscription") if c["subscription_id"] == old_id
    ]
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id) == ("pending", old_id)
    assert row.activated_at is not None
    assert services.expire_trials(now=timezone.now() + timedelta(days=60)) == 0
    assert checkout_for(session).replaces_razorpay_subscription_id == old_id

    # Paid: the new plan replaces it and the retrying one is cancelled then.
    new_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id, status="active", payment_id="pay_new_plan")
    with django_capture_on_commit_callbacks(execute=True):
        verify(api(owner, workspace), new_id, "pay_new_plan")
    row = subscription_row(workspace)
    assert (row.status, row.razorpay_subscription_id, row.plan_id) == ("active", new_id, "seller")
    assert [
        c for c in fake_razorpay.calls_to("cancel_subscription") if c["subscription_id"] == old_id
    ]


def test_a_charge_on_the_superseded_subscription_is_refunded(
    retrying, fake_razorpay, client, django_capture_on_commit_callbacks
):
    from apps.billing.models import StrayPayment

    workspace, owner, old_id = retrying
    session = start_plan(workspace, plan="seller")
    new_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id, status="active", payment_id="pay_new_plan")
    verify(api(owner, workspace), new_id, "pay_new_plan")
    fake_razorpay.payment_by_id["pay_late_retry"] = {
        "id": "pay_late_retry",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }

    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(
            client, charged(old_id, "pay_late_retry", timezone.now()), event_id="late-retry"
        )

    stray = StrayPayment.objects.get(payment_id="pay_late_retry")
    assert stray.refund_id
    assert subscription_row(workspace).razorpay_subscription_id == new_id


def test_a_paid_plan_clears_the_trial_end(fake_razorpay):
    workspace, _owner = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])
    autopay.confirm(checkout_for(session), entity)
    assert subscription_row(workspace).trial_ends_at is None


def test_the_sweep_retries_cancelling_a_replaced_subscription(retrying, fake_razorpay):
    workspace, owner, old_id = retrying
    session = start_plan(workspace, plan="seller")
    new_id = session["subscription_id"]
    fake_razorpay.authenticate_subscription(new_id, status="active", payment_id="pay_new_plan")
    real_cancel = fake_razorpay.cancel_subscription

    def failing_cancel(subscription_id, *, at_cycle_end):
        if subscription_id == old_id:
            raise razorpay_error()
        return real_cancel(subscription_id, at_cycle_end=at_cycle_end)

    fake_razorpay.cancel_subscription = failing_cancel
    verify(api(owner, workspace), new_id, "pay_new_plan")
    fake_razorpay.cancel_subscription = real_cancel
    fake_razorpay.subscriptions[old_id] = {"id": old_id, "status": "pending"}

    tasks.reconcile_autopay_checkouts()

    assert fake_razorpay.subscriptions[old_id]["status"] == "cancelled"
    assert checkout_for(session).replaced_cancelled_at is not None


def razorpay_error():
    from apps.billing.razorpay import RazorpayError

    return RazorpayError("down", status_code=503)


# --- LOW 5: a charge needs a captured status and a payment id ---------------------------------


def test_a_charge_without_a_status_or_id_grants_nothing(client):
    workspace, _ = new_business()
    subscription = legacy(workspace)
    sub_id = subscription.razorpay_subscription_id
    before = subscription.current_period_end
    no_status = charged(sub_id, "pay_nostatus", before)
    del no_status["payload"]["payment"]["entity"]["status"]
    no_id = charged(sub_id, "pay_noid", before)
    del no_id["payload"]["payment"]["entity"]["id"]
    post_webhook(client, no_status, event_id="n1")
    post_webhook(client, no_id, event_id="n2")
    assert subscription_row(workspace).current_period_end == before


# --- LOW 6: a full-price first payment must be the plan amount --------------------------------


def test_a_full_price_payment_of_another_amount_is_not_granted(fake_razorpay):
    workspace, owner = new_business()
    session = start_plan(workspace)
    fake_razorpay.authenticate_subscription(
        session["subscription_id"], status="active", amount=COMPLETE_MONTHLY - 1
    )
    verify(api(owner, workspace), session["subscription_id"])
    assert subscription_row(workspace).status == "awaiting_payment"
    assert checkout_for(session).problem.startswith("Mismatch:")


# --- LOW 7: a refund decision is final ---------------------------------------------------------


def test_a_confirm_after_a_refund_decision_is_not_granted(fake_razorpay):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)
    entity = fake_razorpay.authenticate_subscription(session["subscription_id"])
    AutopayCheckout.objects.filter(razorpay_subscription_id=session["subscription_id"]).update(
        problem="Refund: mandate_not_valid", first_payment_id="pay_auth000001"
    )
    assert autopay.confirm(checkout_for(session), entity) == "refunding"
    assert subscription_row(workspace).status == "pending"


# --- LOW 9: a plan change takes over only from its start --------------------------------------


def test_take_over_needs_its_start(fake_razorpay):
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
    fake_razorpay.authenticate_subscription(change["subscription_id"])
    autopay.confirm(checkout_for(change), fake_razorpay.subscriptions[change["subscription_id"]])

    assert autopay.take_over(checkout_for(change).pk, paid=True) is False
    assert subscription_row(workspace).razorpay_subscription_id == sub_id


# --- LOW 10: stray refunds are recorded and retried -------------------------------------------


def test_a_stray_refund_is_recorded_and_retried_by_reconcile(
    fake_razorpay, client, django_capture_on_commit_callbacks
):
    from apps.billing.models import StrayPayment

    workspace, _ = new_business()
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    AutopayCheckout.objects.filter(razorpay_subscription_id=sub_id).update(status="abandoned")
    fake_razorpay.payment_by_id["pay_stray2"] = {
        "id": "pay_stray2",
        "amount": COMPLETE_MONTHLY,
        "status": "captured",
        "amount_refunded": 0,
    }
    real_refund = fake_razorpay.refund_payment

    def down(*args, **kwargs):
        raise razorpay_error()

    fake_razorpay.refund_payment = down
    with django_capture_on_commit_callbacks(execute=True):
        post_webhook(client, charged(sub_id, "pay_stray2", timezone.now()))
    stray = StrayPayment.objects.get(payment_id="pay_stray2")
    assert not stray.refund_id

    fake_razorpay.refund_payment = real_refund
    tasks.reconcile_autopay_checkouts()
    stray.refresh_from_db()
    assert stray.refund_id
    tasks.reconcile_autopay_checkouts()
    assert len(fake_razorpay.calls_to("refund_payment")) == 1


# --- LOW 12: the add-on payment never extends the offer month ---------------------------------


def test_a_charged_event_for_the_addon_payment_doesnt_extend_the_offer_month(fake_razorpay, client):
    workspace, _ = new_business()
    buy_trial(workspace, fake_razorpay)
    session = start_plan(workspace)
    sub_id = session["subscription_id"]
    entity = fake_razorpay.authenticate_subscription(sub_id, payment_id="pay_addon_x")
    autopay.confirm(checkout_for(session), entity)
    offer_end = subscription_row(workspace).current_period_end
    invoice = Invoice.objects.get(payment_id="pay_addon_x")

    post_webhook(
        client,
        charged(sub_id, "pay_addon_x", timezone.now(), days=90, amount=99_950),
    )

    assert subscription_row(workspace).current_period_end == offer_end
    invoice.refresh_from_db()
    assert invoice.period_end == offer_end


# --- LOW 13: status isn't edited by hand ------------------------------------------------------


def test_subscription_status_is_read_only_in_admin(rf, admin_user):
    workspace, _ = new_business()
    subscription = services.get_subscription(workspace)
    model_admin = site._registry[Subscription]
    request = rf.get("/")
    request.user = admin_user
    readonly = model_admin.get_readonly_fields(request, subscription)
    for field in ("status", "payment_grace_ends_at", "current_period_end", "cancel_at_period_end"):
        assert field in readonly
    assert "end_access_now" in model_admin.get_actions(request)


def test_a_retry_without_a_deadline_gets_one_from_the_hourly_task():
    """Rolling deploy: a row old code moved to pending (no grace) still ends."""
    workspace, _ = new_business()
    legacy(workspace, ended_ago=timedelta(hours=1), status="pending")
    assert subscription_row(workspace).payment_grace_ends_at is None

    autopay.end_cancelled_autopay()

    deadline = subscription_row(workspace).payment_grace_ends_at
    assert deadline is not None
    autopay.end_cancelled_autopay(now=deadline + timedelta(minutes=1))
    assert subscription_row(workspace).status == "halted"
