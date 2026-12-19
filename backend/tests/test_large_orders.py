"""Orders above ₹2,14,74,836.47 (the 4-byte integer limit in paise): checkout, payment, reports."""

import pytest

from apps.catalog.models import Product
from apps.offers.factories import OfferClaimFactory, OfferCodeFactory
from apps.orders.models import Order, OrderItem, StoreSettings
from apps.payments import services as payment_services
from apps.payments.models import PaymentLink
from common.roles import Role

from .test_e2e_commerce_support import (
    body_text,
    buyer_messages,
    checkout_to_payment_choice,
    last_buyer_message,
    only_link,
    option_id,
    pay_online,
)

pytest_plugins = ["tests.test_e2e_commerce_support"]
pytestmark = pytest.mark.django_db

INT4_MAX = 2_147_483_647
PRICE = 1_500_000_000  # ₹1.5 crore, inside the price column
SUBTOTAL = 2 * PRICE
SHIPPING = INT4_MAX
COD_FEE = INT4_MAX


@pytest.fixture
def costly(kaju):
    Product.objects.filter(pk=kaju.pk).update(price_paise=PRICE)
    kaju.refresh_from_db()
    return kaju


@pytest.fixture
def with_fees(store):
    StoreSettings.objects.filter(pk=store.pk).update(
        shipping_fee_paise=SHIPPING, cod_enabled=True, cod_fee_paise=COD_FEE
    )


def test_a_large_order_is_paid_online_and_reported(
    workspace,
    buyer,
    costly,
    with_fees,
    gateway,
    recipient,
    fake_payments,
    auth_client,
    on_commit,
):
    order = pay_online(buyer, workspace, quantity_taps=2)

    total = SUBTOTAL + SHIPPING
    assert SUBTOTAL > INT4_MAX
    assert order.status == Order.Status.PENDING_PAYMENT
    assert (order.subtotal_paise, order.shipping_paise, order.total_paise) == (
        SUBTOTAL,
        SHIPPING,
        total,
    )
    assert OrderItem.objects.get(order=order).line_total_paise == SUBTOTAL
    link = only_link(order)
    assert (link.status, link.amount_paise) == (PaymentLink.Status.CREATED, total)
    assert "₹5,14,74,836.47" in body_text(last_buyer_message(workspace))

    fake_payments.mark_paid(link.provider_link_id)
    with on_commit():
        payment_services.refresh_payment_link(link)

    order.refresh_from_db()
    link.refresh_from_db()
    assert link.status == PaymentLink.Status.PAID
    assert (order.status, order.payment_status) == (Order.Status.CONFIRMED, "paid")
    assert order.amount_paid_paise == total

    client = auth_client(Role.ADMIN)
    detail = client.get(f"/api/v1/orders/{order.pk}/").json()
    assert (detail["total_paise"], detail["amount_paid_paise"]) == (total, total)
    links = client.get("/api/v1/payments/links/", {"order": str(order.pk)}).json()["results"]
    assert [row["amount_paise"] for row in links] == [total]

    # Sums of bigint columns come back from PostgreSQL as numeric: the API must still send ints.
    commerce = client.get("/api/v1/analytics/commerce/")
    assert commerce.status_code == 200, commerce.content
    report = commerce.json()
    overview = client.get("/api/v1/analytics/overview/").json()
    summary = client.get("/api/v1/orders/summary/").json()
    amounts = [
        report["revenue_paise"],
        report["average_order_paise"],
        report["series"][-1]["revenue_paise"],
        *[row["revenue_paise"] for row in report["by_payment_method"]],
        overview["current"]["revenue_paise"],
        summary["today_revenue_paise"],
    ]
    assert amounts == [total] * len(amounts)
    assert [row["revenue_paise"] for row in report["top_products"]] == [SUBTOTAL]
    assert {type(value) for value in amounts} == {int}


def test_a_large_order_with_cash_on_delivery(workspace, buyer, costly, with_fees, on_commit):
    order = checkout_to_payment_choice(buyer, workspace, quantity_taps=2)
    buyer.taps(option_id(last_buyer_message(workspace), "Cash on delivery"), "Cash on delivery")

    order.refresh_from_db()
    assert order.status == Order.Status.CONFIRMED
    assert order.cod_fee_paise == COD_FEE
    assert order.total_paise == SUBTOTAL + SHIPPING + COD_FEE


def test_an_absurd_cart_total_from_whatsapp_does_not_break_checkout(workspace, buyer, kaju):
    buyer.sends_cart(
        [
            {
                "product_retailer_id": kaju.sku,
                "quantity": 1,
                "item_price": 10**19,
                "currency": "INR",
            }
        ]
    )

    order = Order.objects.get(workspace=workspace)
    assert order.status == Order.Status.AWAITING_CONFIRMATION
    assert order.subtotal_paise == kaju.price_paise
    assert order.quoted_total_paise == 2**53 - 1
    assert buyer_messages(workspace)


def test_large_offer_amounts(workspace, auth_client):
    offer = OfferCodeFactory(workspace=workspace)
    claim = OfferClaimFactory(offer=offer, discount_paise=SUBTOTAL)
    client = auth_client(Role.ADMIN)
    url = f"/api/v1/offers/claims/{claim.pk}/redeem/"

    too_much = client.post(url, {"bill_paise": 2**63}, format="json")
    assert too_much.status_code == 400, too_much.content
    assert "bill_paise" in too_much.json()["error"]["details"]

    redeemed = client.post(url, {"bill_paise": SUBTOTAL * 2}, format="json")
    assert redeemed.status_code == 200, redeemed.content
    stats = client.get(f"/api/v1/offers/codes/{offer.pk}/stats/").json()
    assert (stats["discount_paise"], stats["revenue_paise"]) == (SUBTOTAL, SUBTOTAL * 2)
    assert isinstance(stats["revenue_paise"], int)


OVER = INT4_MAX + 1


@pytest.mark.parametrize(
    "field",
    [
        "min_order_paise",
        "shipping_fee_paise",
        "free_shipping_above_paise",
        "cod_fee_paise",
        "cod_max_order_paise",
    ],
)
def test_store_amounts_out_of_range_are_rejected(workspace, auth_client, field):
    client = auth_client(Role.ADMIN)

    over = client.patch("/api/v1/store/settings/", {field: OVER}, format="json")
    most = client.patch("/api/v1/store/settings/", {field: INT4_MAX}, format="json")

    assert over.status_code == 400, over.content
    assert field in over.json()["error"]["details"]
    assert most.status_code == 200, most.content


@pytest.mark.parametrize(
    "changes",
    [
        {"min_order_paise": OVER},
        {"max_discount_paise": OVER},
        {"discount_type": "amount", "discount_value": OVER},
    ],
)
def test_offer_amounts_out_of_range_are_rejected(workspace, auth_client, changes):
    payload = {
        "code": "BIG",
        "title": "Big",
        "reply_text": "Big offer",
        "discount_type": "percent",
        "discount_value": 10,
        "applies_to": "all",
        **changes,
    }

    response = auth_client(Role.ADMIN).post("/api/v1/offers/codes/", payload, format="json")

    assert response.status_code == 400, response.content
    assert set(changes) & set(response.json()["error"]["details"])


@pytest.mark.parametrize("field", ["price_paise", "sale_price_paise", "advance_value"])
def test_product_amounts_out_of_range_are_rejected(workspace, auth_client, field):
    payload = {"name": "Necklace", "sku": "NECK-1", "price_paise": INT4_MAX, field: OVER}

    response = auth_client(Role.ADMIN).post("/api/v1/catalog/products/", payload, format="json")

    assert response.status_code == 400, response.content
    assert field in response.json()["error"]["details"]
