"""Promo codes under real concurrency: separate connections in threads, against PostgreSQL."""

import itertools
import threading
import time

import pytest
from django.db import connection, transaction
from django.test import Client

from apps.billing import promo_codes, services
from apps.billing.models import (
    BillingOrder,
    Invoice,
    Plan,
    PromoCode,
    PromoHold,
    PromoRedemption,
    Subscription,
)

from .helpers import (
    charge_prices_without_gst,
    make_promo,
    order_paid_event,
    order_signature,
    pay_order,
    paying_workspace,
    post_webhook,
    start_promo_order,
)

pytestmark = pytest.mark.django_db(transaction=True)

ROUNDS = 5


@pytest.fixture(autouse=True)
def _pay_once_and_promo_codes_on(settings):
    """Pay once and promo codes are off for customers (billing-paid-trial.md); their kept code is
    tested with both switched back on."""
    settings.BILLING_PAY_ONCE_ENABLED = True
    settings.BILLING_PROMO_CODES_ENABLED = True


@pytest.fixture(autouse=True)
def _razorpay_without_gst(settings):
    charge_prices_without_gst(settings)


def race(*calls) -> list:
    """Run the calls at the same moment, each on its own connection; results (or exceptions)
    in order."""
    barrier = threading.Barrier(len(calls))
    results: list = [None] * len(calls)

    def run(index, call):
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except Exception as exc:
            results[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=item) for item in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    return results


def test_two_workspaces_race_for_the_last_use():
    for number in range(ROUNDS):
        make_promo(f"LAST{number}", max_uses=1)
        pair = [paying_workspace(), paying_workspace()]

        results = race(*(lambda w=w, n=number: start_promo_order(w, f"LAST{n}") for w in pair))

        assert sorted(type(result) for result in results if not isinstance(result, str)) == [
            promo_codes.PromoCodeUsedUp
        ]
        assert PromoHold.objects.filter(promo_code__code=f"LAST{number}").count() == 1
        assert BillingOrder.objects.filter(promo_code__code=f"LAST{number}").count() == 1


def test_one_workspace_starting_twice_gets_one_order(fake_razorpay, monkeypatch):
    make_promo(max_uses=1)
    create = fake_razorpay.create_order
    both_asked = threading.Barrier(2)

    def create_order(**kwargs):
        both_asked.wait(timeout=10)  # neither has stored an order yet
        return create(**kwargs)

    monkeypatch.setattr(fake_razorpay, "create_order", create_order)
    workspace = paying_workspace()

    first, second = race(*[lambda: start_promo_order(workspace)] * 2)

    assert isinstance(first, str), first
    assert first == second
    assert len(fake_razorpay.orders) == 2  # the other one was never shown to anyone
    assert BillingOrder.objects.get().order_id == first
    assert PromoHold.objects.count() == 1


def test_razorpay_is_called_without_a_transaction_or_locks(fake_razorpay, monkeypatch):
    make_promo()
    create, fetch = fake_razorpay.create_order, fake_razorpay.fetch_order
    seen = []

    def outside(call):
        def wrapped(*args, **kwargs):
            seen.append(connection.in_atomic_block)
            return call(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(fake_razorpay, "create_order", outside(create))
    monkeypatch.setattr(fake_razorpay, "fetch_order", outside(fetch))
    workspace = paying_workspace()

    assert start_promo_order(workspace) == start_promo_order(workspace)

    assert seen == [False, False]


def test_the_webhook_and_the_return_page_at_once(fake_razorpay, django_user_model):
    for number in range(ROUNDS):
        make_promo(f"CODE{number}")
        workspace = paying_workspace()
        order_id = start_promo_order(workspace, f"CODE{number}")
        payment_id = f"pay_{number}"
        fake_razorpay.pay_order(order_id, payment_id=payment_id)

        def webhook(order_id=order_id, payment_id=payment_id, number=number):
            event = order_paid_event(order_id, 169915, payment_id=payment_id)
            return post_webhook(Client(), event, event_id=f"evt_{number}").status_code

        def return_page(workspace=workspace, order_id=order_id, payment_id=payment_id):
            return services.verify_checkout(
                workspace=workspace,
                razorpay_payment_id=payment_id,
                razorpay_order_id=order_id,
                razorpay_signature=order_signature(payment_id, order_id),
            ).status

        assert race(webhook, return_page) == [200, "active"]
        assert PromoRedemption.objects.filter(workspace=workspace).count() == 1
        assert Invoice.objects.filter(workspace=workspace).count() == 1


def test_two_discounted_orders_of_a_workspace_paid_at_once():
    make_promo()
    workspace = paying_workspace()
    seller = start_promo_order(workspace, plan="seller")
    complete = start_promo_order(workspace, plan="complete")

    assert race(lambda: pay_order(seller), lambda: pay_order(complete)) == [True, True]

    assert PromoRedemption.objects.filter(workspace=workspace).count() == 1
    assert Invoice.objects.filter(workspace=workspace).count() == 2
    assert promo_codes.paid_without_use().count() == 1


def test_paying_never_deadlocks_with_a_checkout_that_holds_the_code():
    """A checkout holds the code and then stores an order that refers to its plan; a payment for
    the same plan waits for the code. It must not hold the plan or the workspace meanwhile."""
    promo = make_promo()
    order_id = start_promo_order(paying_workspace())
    other = paying_workspace()
    services.get_subscription(other)
    plan = Plan.objects.get(slug="complete")
    result = []

    def fulfil():
        try:
            result.append(pay_order(order_id))
        except Exception as exc:
            result.append(exc)
        finally:
            connection.close()

    payment = threading.Thread(target=fulfil)
    with transaction.atomic():
        Subscription.objects.select_for_update().get(workspace=other)
        reservation = promo_codes.reserve(
            promo.code,
            workspace=other,
            plan=plan,
            list_price_paise=199900,
            buyer_state_code="27",
        )
        payment.start()
        wait_until_blocked()
        promo_codes.confirm(reservation, workspace=other, plan=plan, order_id="order_second")
    payment.join(timeout=30)

    assert result == [True]
    assert BillingOrder.objects.filter(order_id="order_second").exists()


def wait_until_blocked() -> None:
    """Until another connection to the test database waits for a lock."""
    for _ in range(100):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_stat_clear_snapshot()")  # else one answer per transaction
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock'"
            )
            if cursor.fetchone()[0]:
                return
        time.sleep(0.05)
    raise AssertionError("Nothing waited for a lock.")


def test_many_checkouts_and_payments_never_exceed_the_limit():
    """A small storm on one code: no deadlock, and never more uses and holds than allowed."""
    promo = make_promo(max_uses=3)
    plans = itertools.cycle(["seller", "marketer", "complete"])

    def buy(workspace, plan):
        return pay_order(start_promo_order(workspace, plan=plan))

    buyers = [(paying_workspace(), next(plans)) for _ in range(8)]
    results = race(*(lambda b=buyer: buy(*b) for buyer in buyers))

    refused = [result for result in results if result is not True]
    assert len(refused) == 5, results
    assert all(isinstance(result, promo_codes.PromoCodeUsedUp) for result in refused), results
    assert promo.redemptions.count() == 3
    assert not PromoHold.objects.exists()


def test_turning_a_code_off_during_checkouts_is_clean():
    promo = make_promo()
    buyers = [paying_workspace() for _ in range(4)]

    def turn_off():
        PromoCode.objects.filter(pk=promo.pk).update(is_active=False)

    *results, _ = race(*(lambda w=w: start_promo_order(w) for w in buyers), turn_off)

    for result in results:
        assert isinstance(result, str | promo_codes.PromoCodeInvalid), result
    started = sum(isinstance(result, str) for result in results)
    assert BillingOrder.objects.count() == PromoHold.objects.count() == started
