"""A late payment revives a closed order: the claim behind its discount is used again."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.offers import services
from apps.offers.factories import OfferClaimFactory
from apps.offers.models import OfferClaim
from apps.orders import checkout, lifecycle
from apps.orders.factories import OrderFactory, OrderItemFactory
from apps.orders.models import Order
from apps.payments.factories import PaymentLinkFactory
from common import events

pytestmark = pytest.mark.django_db


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def new_order(conversation, product, **fields) -> Order:
    values = {
        "workspace": conversation.workspace,
        "contact": conversation.contact,
        "conversation": conversation,
        "phone_number": conversation.phone_number,
        "status": Order.Status.AWAITING_PAYMENT_METHOD,
        "payment_status": Order.PaymentStatus.UNPAID,
        "payment_method": "",
        "subtotal_paise": product.price_paise,
        "total_paise": product.price_paise,
        "expires_at": timezone.now() + timedelta(minutes=35),
        **fields,
    }
    order = OrderFactory(**values)
    OrderItemFactory(
        order=order, product=product, sku=product.sku, unit_price_paise=product.price_paise
    )
    return order


@pytest.fixture
def claim(offer, contact):
    return OfferClaimFactory(offer=offer, contact=contact)


@pytest.fixture(params=["expired", "cancelled"])
def closed_order(request, conversation, store, product, claim, commit):
    """An order with the DIWALI discount that expired or that the buyer cancelled."""
    order = new_order(conversation, product)
    assert checkout._apply_offer(order) is True
    with commit():
        if request.param == "expired":
            checkout.expire_checkouts(now=timezone.now() + timedelta(hours=1))
        else:
            lifecycle.cancel_order(order, actor="buyer", notify_buyer=False)
    order.refresh_from_db()
    claim.refresh_from_db()
    assert order.status == request.param
    assert (claim.status, claim.order_id) == ("claimed", None)  # closing it freed the claim
    return order


def pay(order, commit) -> Order:
    link = PaymentLinkFactory(order=order, status="paid", amount_paise=order.total_paise)
    event = events.PaymentLinkPaid(
        workspace_id=order.workspace_id,
        order_id=order.pk,
        payment_link_id=link.pk,
        provider="razorpay",
        provider_link_id=link.provider_link_id,
        provider_payment_id="pay_late",
        amount_paise=link.amount_paise,
        currency="INR",
        paid_at=timezone.now(),
    )
    with commit():
        assert events.emit(events.payment_link_paid, event) == []
        assert events.emit(events.payment_link_paid, event) == []
    order.refresh_from_db()
    return order


def test_a_revived_order_takes_its_claim_back(closed_order, claim, conversation, product, commit):
    discount = closed_order.discount_paise
    order = pay(closed_order, commit)

    assert (order.status, order.discount_paise) == (Order.Status.CONFIRMED, discount)
    claim.refresh_from_db()
    assert (claim.status, claim.order_id, claim.discount_paise) == ("applied", order.pk, discount)
    # The buyer can't use the offer a second time.
    assert services.apply_to_checkout(new_order(conversation, product)) is None

    services.redeem_for_order_id(order.workspace_id, order.pk, bill_paise=order.total_paise)
    assert OfferClaim.objects.filter(status="redeemed").count() == 1


def test_a_claim_used_on_another_order_stays_there(
    closed_order, claim, conversation, product, commit
):
    other = new_order(conversation, product)
    assert services.apply_to_checkout(other) is not None
    total, discount = closed_order.total_paise, closed_order.discount_paise

    order = pay(closed_order, commit)

    assert order.status == Order.Status.CONFIRMED
    assert (order.total_paise, order.discount_paise) == (total, discount)
    assert order.payment_status == "paid"
    claim.refresh_from_db()
    assert (claim.status, claim.order_id) == ("applied", other.pk)
    assert services.uses_count(claim.offer) == 1


def test_a_claim_redeemed_at_the_counter_stays_redeemed(closed_order, claim, commit):
    services.redeem_claim(claim, bill_paise=100)

    pay(closed_order, commit)

    claim.refresh_from_db()
    assert (claim.status, claim.order_id, claim.bill_paise) == ("redeemed", None, 100)


def test_a_claim_of_an_offer_that_ended_meanwhile_is_taken_back(closed_order, claim, commit):
    claim.offer.ends_at = timezone.now() - timedelta(minutes=1)
    claim.offer.save()
    services.expire_claims()

    order = pay(closed_order, commit)

    claim.refresh_from_db()
    assert (claim.status, claim.order_id) == ("applied", order.pk)


def test_an_order_without_an_offer_takes_none(conversation, store, product, claim, commit):
    order = new_order(conversation, product, status=Order.Status.EXPIRED)

    order = pay(order, commit)

    assert order.status == Order.Status.CONFIRMED
    claim.refresh_from_db()
    assert claim.status == "claimed"
