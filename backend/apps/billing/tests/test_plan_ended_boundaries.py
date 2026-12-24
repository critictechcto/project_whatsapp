"""The moment access ends (docs/contracts/billing-paid-trial.md, "When access ends"): sending
follows the status, which the billing tasks change exactly at the period, grace or trial end.
Until a task has ended a row it may still send; from then on it can't."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import autopay, entitlements, services, transitions
from apps.billing.models import Subscription

pytestmark = pytest.mark.django_db

TICK = timedelta(microseconds=1)


def row(workspace) -> Subscription:
    entitlements.clear_cache(workspace)
    return Subscription.objects.get(workspace=workspace)


def set_row(workspace, **fields) -> None:
    services.get_subscription(workspace)
    Subscription.objects.filter(workspace=workspace).update(**fields)
    entitlements.clear_cache(workspace)


def test_a_prepaid_plan_ends_exactly_at_its_period_end(workspace):
    end = timezone.now().replace(microsecond=0) + timedelta(hours=1)
    set_row(
        workspace,
        status="active",
        provider="razorpay",
        prepaid=True,
        activated_at=end - timedelta(days=30),
        current_period_start=end - timedelta(days=30),
        current_period_end=end,
    )

    assert services.expire_prepaid(now=end - TICK) == 0
    assert entitlements.can_send(workspace) is True

    assert services.expire_prepaid(now=end) == 1
    ended = row(workspace)
    assert (ended.status, ended.access_ended_at) == ("expired", end)
    assert entitlements.send_block_reason(workspace) == "plan_ended"


def test_a_plan_cancelled_at_period_end_keeps_sending_until_that_end(workspace, fake_razorpay):
    end = timezone.now().replace(microsecond=0) + timedelta(hours=1)
    set_row(
        workspace,
        status="active",
        provider="razorpay",
        razorpay_subscription_id="sub_cancelling",
        cancel_at_period_end=True,
        activated_at=end - timedelta(days=30),
        current_period_start=end - timedelta(days=30),
        current_period_end=end,
    )
    fake_razorpay.subscriptions["sub_cancelling"] = {"id": "sub_cancelling", "status": "cancelled"}

    autopay.end_cancelled_autopay(now=end - TICK)
    assert row(workspace).status == "active"
    assert entitlements.can_send(workspace) is True

    autopay.end_cancelled_autopay(now=end)
    ended = row(workspace)
    assert (ended.status, ended.access_ended_at) == ("cancelled", end)
    assert entitlements.can_send(workspace) is False


def test_the_payment_grace_ends_exactly_at_its_deadline(workspace, fake_razorpay):
    deadline = timezone.now().replace(microsecond=0) + timedelta(hours=1)
    set_row(
        workspace,
        status="pending",
        provider="razorpay",
        razorpay_subscription_id="sub_retrying",
        activated_at=deadline - timedelta(days=34),
        current_period_start=deadline - timedelta(days=34),
        current_period_end=deadline - timedelta(days=4),
        payment_grace_ends_at=deadline,
    )
    fake_razorpay.subscriptions["sub_retrying"] = {"id": "sub_retrying", "status": "halted"}
    fake_razorpay.invoices["sub_retrying"] = []

    autopay.end_cancelled_autopay(now=deadline - TICK)
    assert row(workspace).status == "pending"
    assert entitlements.can_send(workspace) is True

    autopay.end_cancelled_autopay(now=deadline)
    ended = row(workspace)
    assert (ended.status, ended.access_ended_at) == ("halted", deadline)
    assert entitlements.send_block_reason(workspace) == "plan_ended"


def test_a_trial_ends_exactly_at_its_end(workspace):
    end = timezone.now().replace(microsecond=0) + timedelta(hours=1)
    set_row(workspace, status="trialing", trial_ends_at=end)

    assert services.expire_trials(now=end - TICK) == 0
    assert entitlements.can_send(workspace) is True

    assert services.expire_trials(now=end) == 1
    ended = row(workspace)
    assert (ended.status, ended.access_ended_at) == ("expired", end)
    assert entitlements.can_send(workspace) is False


def test_a_paid_plan_again_unblocks_sending_and_keeps_the_end_time(workspace):
    end = timezone.now() - timedelta(days=2)
    set_row(workspace, status="expired", access_ended_at=end)
    subscription = services.get_subscription(workspace)
    now = timezone.now()

    transitions.grant_paid_period(
        subscription, now=now, period_start=now, period_end=now + timedelta(days=30)
    )
    subscription.save()

    assert row(workspace).access_ended_at == end
    assert entitlements.can_send(workspace) is True


def test_an_unpaid_plan_change_on_a_row_ended_without_an_end_time_records_one(workspace):
    """Like a new paid period or trial: old queued messages must stay unsent."""
    set_row(workspace, status="halted", access_ended_at=None)
    subscription = services.get_subscription(workspace)
    now = timezone.now()

    transitions.apply_change(
        subscription,
        razorpay_subscription_id="sub_change_unpaid",
        plan=subscription.plan,
        interval="monthly",
        starts_at=now,
        paid=False,
        period_end=now + timedelta(days=30),
        now=now,
    )

    assert (subscription.status, subscription.access_ended_at) == ("pending", now)


def test_an_unpaid_plan_change_keeps_a_recorded_end_time(workspace):
    end = timezone.now() - timedelta(days=3)
    set_row(workspace, status="halted", access_ended_at=end)
    subscription = services.get_subscription(workspace)
    now = timezone.now()

    transitions.apply_change(
        subscription,
        razorpay_subscription_id="sub_change_unpaid",
        plan=subscription.plan,
        interval="monthly",
        starts_at=now,
        paid=False,
        period_end=now + timedelta(days=30),
        now=now,
    )

    assert subscription.access_ended_at == end
