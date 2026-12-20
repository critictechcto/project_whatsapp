"""A payment survives a failed receiver, a failed buyer message and a buyer who taps meanwhile."""

import threading
from datetime import timedelta

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.db import OperationalError, connection, connections
from django.utils import timezone

from apps.catalog.factories import ProductFactory
from apps.orders import checkout, lifecycle
from apps.orders.models import Order
from apps.payments import services as payment_services
from apps.payments.factories import PaymentLinkFactory
from common import events
from common.commerce import build_reply_id

from .helpers import (
    event_types,
    last_outbound,
    outbound,
    paid_event,
    pending_order,
    press,
    refresh,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def tracked(workspace):
    return ProductFactory(workspace=workspace, price_paise=24900, stock_qty=5)


@pytest.fixture
def send_link(workspace, online, fake_payments):
    """A payment link of the order on the fake gateway."""

    def make(order, attempt=1):
        return payment_services.create_payment_link(
            workspace=workspace,
            order_id=order.pk,
            reference_id=f"{order.number}-{attempt}",
            amount_paise=order.total_paise,
            description="Order",
            customer_name="Asha",
            customer_phone_e164="+919876543210",
            expire_by=timezone.now() + timedelta(minutes=30),
        )

    return make


@pytest.fixture
def fail_once(monkeypatch):
    """The orders receiver fails the first time, as with a deadlock or a lost connection."""
    real, calls = checkout.on_payment_link_paid, []

    def flaky(event):
        calls.append(event)
        if len(calls) == 1:
            raise OperationalError("deadlock detected")
        return real(event)

    monkeypatch.setattr(checkout, "on_payment_link_paid", flaky)
    return calls


# --- A failed receiver --------------------------------------------------------------------------


def test_a_payment_the_receiver_missed_is_recorded_later(
    conversation, tracked, send_link, fake_payments, fail_once, commit
):
    order = pending_order(conversation, tracked, quantity=2)
    link = send_link(order)
    fake_payments.mark_paid(link.provider_link_id)

    with commit():
        payment_services.refresh_payment_link(link)
    order = refresh(order)
    assert (order.status, order.payment_status) == (Order.Status.PENDING_PAYMENT, "unpaid")

    # The checkout deadline passes before the next attempt: the paid order must not expire.
    with commit():
        assert checkout.expire_checkouts(now=order.expires_at + timedelta(minutes=1)) == 0
    assert refresh(order).status == Order.Status.PENDING_PAYMENT

    with commit():
        for minute in (3, 30, 600):
            payment_services.poll_due_links(now=timezone.now() + timedelta(minutes=minute))

    order = refresh(order)
    assert (order.status, order.payment_status) == (Order.Status.CONFIRMED, "paid")
    assert order.amount_paid_paise == order.total_paise
    assert event_types(order).count("payment_received") == 1
    assert len(fail_once) == 2
    assert "confirmed" in last_outbound(conversation.contact).text


def test_a_missed_second_payment_is_recorded_once(
    conversation, tracked, send_link, fake_payments, fail_once, commit
):
    """A payment that only asks for a refund is recorded per link too, so it isn't repeated."""
    order = pending_order(
        conversation, tracked, status=Order.Status.CONFIRMED, payment_status="paid"
    )
    link = send_link(order)
    fake_payments.mark_paid(link.provider_link_id)

    with commit():
        payment_services.refresh_payment_link(link)
    with commit():
        for minute in (3, 30, 600, 6000):
            payment_services.poll_due_links(now=timezone.now() + timedelta(minutes=minute))
    events.emit(events.payment_link_paid, fail_once[0])

    assert len(fail_once) == 3  # the failure, the retry and the repeat above
    [received] = order.events.filter(type="payment_received")
    assert "Refund" in received.detail


def test_an_overdue_order_with_a_recorded_payment_is_not_held_back(conversation, tracked):
    """Only a payment without its event keeps a checkout open."""
    order = pending_order(conversation, tracked, expires_at=timezone.now() - timedelta(minutes=1))
    link = PaymentLinkFactory(order=order, status="paid")

    assert checkout.expire_checkouts() == 0

    order.events.create(
        workspace=order.workspace,
        type="payment_received",
        metadata={"payment_link_id": str(link.pk)},
    )
    assert checkout.expire_checkouts() == 1


# --- The buyer message --------------------------------------------------------------------------


@pytest.mark.parametrize("stock_qty", [5, 0], ids=["confirmed", "needs_attention"])
def test_a_failed_buyer_message_does_not_undo_the_payment(
    conversation, tracked, monkeypatch, commit, stock_qty
):
    tracked.stock_qty = stock_qty
    tracked.save()
    order = pending_order(
        conversation, tracked, status=Order.Status.AWAITING_PAYMENT_METHOD, stock_reserved=False
    )
    link = PaymentLinkFactory(order=order, status="paid")

    def broken(*args, **kwargs):
        raise RuntimeError("no conversation")

    monkeypatch.setattr(checkout.buyer, "send_to_buyer", broken)

    with commit():
        assert events.emit(events.payment_link_paid, paid_event(link)) == []

    order = refresh(order)
    expected = Order.Status.CONFIRMED if stock_qty else Order.Status.NEEDS_ATTENTION
    assert (order.status, order.payment_status) == (expected, "paid")


def _blocks_another_transaction() -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted "
            "AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
        )
        return cursor.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_a_payment_and_a_buyer_reply_do_not_deadlock(conversation, tracked, monkeypatch):
    """The buyer taps *Cancel* (locks the conversation, then the order) while their payment is
    recorded (locks the order). Both transactions are real."""
    order = pending_order(conversation, tracked, quantity=2)
    link = PaymentLinkFactory(order=order, status="paid")
    order_locked = threading.Event()
    real_lock_order = lifecycle.lock_order
    errors, blocked = [], []

    def lock_order(order_id, **kwargs):
        locked = real_lock_order(order_id, **kwargs)
        if threading.current_thread().name == "payment" and not order_locked.is_set():
            order_locked.set()
            # Go on only when the buyer's reply waits for this order.
            for _ in range(200):
                if _blocks_another_transaction():
                    blocked.append(True)
                    break
                threading.Event().wait(0.05)
        return locked

    monkeypatch.setattr(lifecycle, "lock_order", lock_order)

    def pay():
        checkout.on_payment_link_paid(paid_event(link))

    def tap():
        assert order_locked.wait(10)
        press(conversation, build_reply_id("chk", "cancel", order.pk))

    def run(work):
        try:
            work()
        except Exception as exc:
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=run, args=(work,), name=name)
        for name, work in (("payment", pay), ("tap", tap))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()

    assert blocked, "the buyer's reply never waited for the order"
    assert errors == []
    order = refresh(order)
    assert (order.status, order.payment_status) == (Order.Status.CONFIRMED, "paid")
    texts = [message.text for message in outbound(conversation.contact)]
    assert any("confirmed" in text for text in texts)
    assert any(checkout.STALE_TEXT in text for text in texts)


# --- The soft time limit ------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["cancel_link", "release_stock", "buyer_message"])
def test_the_soft_time_limit_ends_the_expiry_run(conversation, tracked, monkeypatch, where):
    order = pending_order(conversation, tracked, expires_at=timezone.now() - timedelta(minutes=1))
    PaymentLinkFactory(order=order)

    def out_of_time(*args, **kwargs):
        raise SoftTimeLimitExceeded()

    module, name = {
        "cancel_link": (payment_services, "cancel_payment_link"),
        "release_stock": (lifecycle, "release_stock"),
        "buyer_message": (checkout.buyer, "send_to_buyer"),
    }[where]
    monkeypatch.setattr(module, name, out_of_time)

    with pytest.raises(SoftTimeLimitExceeded):
        checkout.expire_checkouts()

    order = refresh(order)
    assert (order.status, order.stock_reserved) == (Order.Status.PENDING_PAYMENT, True)
