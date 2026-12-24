"""Razorpay API access (auto-pay subscriptions and one-time orders) and signature checks.

Always go through :func:`get_razorpay_client`; tests install :class:`FakeRazorpayClient` with
:func:`override_razorpay_client` and never reach the network. Never log key secrets, webhook
secrets or signatures.

The HTTP transport, errors and webhook signature check live in :mod:`common.razorpay` (shared with
``apps.payments``); the names are re-exported here for existing imports.

Razorpay plans (``RAZORPAY_PLAN_IDS``) must be created with GST-inclusive amounts: Razorpay charges
the plan amount as is, while UpChatz prices exclude GST and invoices add it on top.
"""

import itertools
import logging
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from django.conf import settings
from django.utils.module_loading import import_string

from common.razorpay import (
    API_BASE_URL,
    JSON,
    RazorpayError,
    RazorpayNotConfigured,
    RazorpayTransport,
    checked_id,
    hmac_sha256_hex,
    signature_matches,
    webhook_signature_is_valid,
)

__all__ = (
    "API_BASE_URL",
    "JSON",
    "TOTAL_COUNT",
    "FakeRazorpayClient",
    "HttpRazorpayClient",
    "OfferMismatch",
    "OfferNotConfigured",
    "OfferSubscription",
    "RazorpayClient",
    "RazorpayError",
    "RazorpayNotConfigured",
    "checkout_signature_is_valid",
    "create_first_month_offer_subscription",
    "first_paid_invoice",
    "get_razorpay_client",
    "order_signature_is_valid",
    "override_razorpay_client",
    "plan_for_razorpay_plan_id",
    "plan_id_for",
    "webhook_signature_is_valid",
)

logger = logging.getLogger(__name__)

# Billing cycles before a Razorpay subscription completes (10 years either way).
TOTAL_COUNT = {"monthly": 120, "annual": 10}


class RazorpayClient(Protocol):
    def create_subscription(
        self,
        *,
        plan_id: str,
        total_count: int,
        notes: Mapping[str, str],
        start_at: int | None = None,
        addons: Sequence[Mapping[str, Any]] | None = None,
        offer_id: str | None = None,
        customer_notify: bool = True,
    ) -> JSON: ...

    def fetch_subscription(self, subscription_id: str) -> JSON: ...

    def fetch_subscription_invoices(self, subscription_id: str) -> list[JSON]: ...

    def fetch_payment(self, payment_id: str) -> JSON: ...

    def refund_payment(self, payment_id: str, *, amount: int, notes: Mapping[str, str]) -> JSON: ...

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> JSON: ...

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: Mapping[str, str]
    ) -> JSON: ...

    def fetch_order(self, order_id: str) -> JSON: ...

    def fetch_order_payments(self, order_id: str) -> list[JSON]: ...

    def fetch_plan(self, plan_id: str) -> JSON: ...


def _checked_id(subscription_id: str) -> str:
    return checked_id(subscription_id, label="Razorpay subscription id")


def _checked_order_id(order_id: str) -> str:
    return checked_id(order_id, label="Razorpay order id")


class HttpRazorpayClient(RazorpayTransport):
    """Subscriptions and orders over the shared Razorpay transport (basic auth with the platform
    keys)."""

    def create_subscription(
        self,
        *,
        plan_id: str,
        total_count: int,
        notes: Mapping[str, str],
        start_at: int | None = None,
        addons: Sequence[Mapping[str, Any]] | None = None,
        offer_id: str | None = None,
        customer_notify: bool = True,
    ) -> JSON:
        """``POST /v1/subscriptions``. ``start_at`` (unix seconds) delays the first plan charge;
        ``addons`` are charged when the customer approves the mandate; ``offer_id`` applies a
        Razorpay Offer."""
        body: dict[str, Any] = {
            "plan_id": plan_id,
            "total_count": total_count,
            "quantity": 1,
            "customer_notify": 1 if customer_notify else 0,
            "notes": dict(notes),
        }
        if start_at is not None:
            body["start_at"] = int(start_at)
        if addons:
            body["addons"] = [dict(addon) for addon in addons]
        if offer_id:
            body["offer_id"] = offer_id
        return self.request("POST", "/subscriptions", json=body)

    def fetch_subscription(self, subscription_id: str) -> JSON:
        return self.request("GET", f"/subscriptions/{_checked_id(subscription_id)}")

    def fetch_subscription_invoices(self, subscription_id: str) -> list[JSON]:
        """``GET /v1/invoices?subscription_id=``: the subscription's invoices (the add-on's
        authorisation invoice, then one per charge)."""
        data = self.request("GET", f"/invoices?subscription_id={_checked_id(subscription_id)}")
        items = data.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def fetch_payment(self, payment_id: str) -> JSON:
        """``GET /v1/payments/{id}``."""
        return self.request(
            "GET", f"/payments/{checked_id(payment_id, label='Razorpay payment id')}"
        )

    def refund_payment(self, payment_id: str, *, amount: int, notes: Mapping[str, str]) -> JSON:
        """``POST /v1/payments/{id}/refund``: refund ``amount`` paise of a captured payment."""
        return self.request(
            "POST",
            f"/payments/{checked_id(payment_id, label='Razorpay payment id')}/refund",
            json={"amount": amount, "notes": dict(notes)},
        )

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> JSON:
        return self.request(
            "POST",
            f"/subscriptions/{_checked_id(subscription_id)}/cancel",
            json={"cancel_at_cycle_end": 1 if at_cycle_end else 0},
        )

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: Mapping[str, str]
    ) -> JSON:
        """``POST /v1/orders``: one payment of ``amount`` paise (a prepaid plan period)."""
        body = {"amount": amount, "currency": currency, "receipt": receipt, "notes": dict(notes)}
        return self.request("POST", "/orders", json=body)

    def fetch_order(self, order_id: str) -> JSON:
        return self.request("GET", f"/orders/{_checked_order_id(order_id)}")

    def fetch_order_payments(self, order_id: str) -> list[JSON]:
        """The order's payment attempts (``items`` of the collection), oldest first."""
        data = self.request("GET", f"/orders/{_checked_order_id(order_id)}/payments")
        items = data.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def fetch_plan(self, plan_id: str) -> JSON:
        """``GET /v1/plans/{id}``: the plan's period and its ``item`` (amount, currency)."""
        return self.request("GET", f"/plans/{checked_id(plan_id, label='Razorpay plan id')}")

    def _request(self, method: str, path: str, *, json: JSON | None = None) -> JSON:
        """Kept for callers of the wave-2 private name."""
        return self.request(method, path, json=json)


# Test fixtures for the fake's default plans: price before GST per month (annual = 10 months).
FAKE_MONTHLY_PRICES_PAISE = {
    "seller": 1_499_00,
    "marketer": 999_00,
    "complete": 1_999_00,
    # Retired plans, still priced so tests of existing legacy subscriptions can map them.
    "starter": 999_00,
    "growth": 2_499_00,
    "pro": 5_999_00,
}
FAKE_ANNUAL_MONTHS = 10


def _fake_gst_inclusive(price_paise: int) -> int:
    """What Razorpay would charge for ``price_paise`` with the GST settings now in force."""
    from .invoices import compute_gst

    rate = settings.BILLING_GST_RATE_PERCENT if settings.BILLING_GST_ENABLED else 0
    seller = settings.BILLING_SELLER_STATE_CODE
    return compute_gst(
        price_paise, buyer_state_code=seller, seller_state_code=seller, rate_percent=rate
    ).total_paise


def fake_plan_entity(
    plan_id: str,
    *,
    amount: int,
    period: str = "monthly",
    interval: int = 1,
    currency: str = "INR",
    name: str = "",
) -> JSON:
    """A Razorpay ``plan`` entity."""
    return {
        "id": plan_id,
        "entity": "plan",
        "period": period,
        "interval": interval,
        "item": {
            "id": f"item_{plan_id}"[:64],
            "name": name or plan_id,
            "amount": amount,
            "currency": currency,
        },
        "notes": {},
    }


class FakeRazorpayClient:
    """In-memory Razorpay for tests. ``calls`` records every call; set ``fail_with`` to raise.

    It knows a plan for each id of the test ``RAZORPAY_PLAN_IDS`` (``plan_test_<slug>_<interval>``,
    priced from :data:`FAKE_MONTHLY_PRICES_PAISE` and GST-inclusive under the current GST
    settings); :meth:`add_plan` adds (or replaces) others."""

    def __init__(self) -> None:
        self.subscriptions: dict[str, JSON] = {}
        self.orders: dict[str, JSON] = {}
        self.payments: dict[str, list[JSON]] = {}
        self.plans: dict[str, JSON] = {}
        self.invoices: dict[str, list[JSON]] = {}
        self.payment_by_id: dict[str, JSON] = {}
        self.refunds: list[JSON] = []
        # Razorpay Offers: first-cycle amount (paise, as charged) per offer id.
        self.offer_first_amounts: dict[str, int] = {}
        # Optional: the amount Razorpay charges for a plan id (None: unknown).
        self.plan_amount_lookup = None
        self.calls: list[tuple[str, dict]] = []
        self.fail_with: RazorpayError | None = None
        self._ids = itertools.count(1)

    def add_plan(self, plan_id: str, **kwargs: Any) -> JSON:
        """Add a plan (``amount`` in paise, as charged; ``period``, ``interval``, ``currency``,
        ``name`` optional)."""
        entity = fake_plan_entity(plan_id, **kwargs)
        self.plans[plan_id] = entity
        return dict(entity)

    def fetch_plan(self, plan_id: str) -> JSON:
        self._record("fetch_plan", plan_id=plan_id)
        entity = self.plans.get(plan_id) or self._default_plan(plan_id)
        if entity is None:
            raise RazorpayError(
                "The id provided does not exist", status_code=400, code="BAD_REQUEST_ERROR"
            )
        return {**entity, "item": dict(entity["item"])}

    @staticmethod
    def _default_plan(plan_id: str) -> JSON | None:
        prefix, _, interval = plan_id.rpartition("_")
        slug = prefix.removeprefix("plan_test_")
        monthly = FAKE_MONTHLY_PRICES_PAISE.get(slug)
        if not prefix.startswith("plan_test_") or monthly is None:
            return None
        if interval == "monthly":
            return fake_plan_entity(
                plan_id, amount=_fake_gst_inclusive(monthly), name=f"{slug.title()} monthly"
            )
        if interval == "annual":
            return fake_plan_entity(
                plan_id,
                amount=_fake_gst_inclusive(monthly * FAKE_ANNUAL_MONTHS),
                period="yearly",
                name=f"{slug.title()} annual",
            )
        return None

    def create_subscription(
        self,
        *,
        plan_id: str,
        total_count: int,
        notes: Mapping[str, str],
        start_at: int | None = None,
        addons: Sequence[Mapping[str, Any]] | None = None,
        offer_id: str | None = None,
        customer_notify: bool = True,
    ) -> JSON:
        self._record(
            "create_subscription",
            plan_id=plan_id,
            total_count=total_count,
            notes=notes,
            start_at=start_at,
            addons=[dict(addon) for addon in addons or ()],
            offer_id=offer_id,
            customer_notify=customer_notify,
        )
        subscription_id = f"sub_fake{next(self._ids):06d}"
        entity = {
            "id": subscription_id,
            "entity": "subscription",
            "plan_id": plan_id,
            "status": "created",
            "total_count": total_count,
            "paid_count": 0,
            "current_start": None,
            "current_end": None,
            "start_at": start_at,
            "charge_at": start_at,
            "offer_id": offer_id,
            "customer_id": None,
            "notes": dict(notes),
            "short_url": f"https://rzp.io/i/{subscription_id}",
        }
        self.subscriptions[subscription_id] = entity
        # The amount Razorpay asks for at approval: the add-ons; with an offer, the plan amount
        # less the offer (``offer_first_amounts``); otherwise the plan amount.
        if addons:
            first = sum(int(addon["item"]["amount"]) for addon in addons)
        elif offer_id:
            # Unknown offers show no amount before approval (as Razorpay may not).
            first = self.offer_first_amounts.get(offer_id, 0)
        else:
            first = self._plan_amount(plan_id) if start_at is None else 0
        self.invoices[subscription_id] = []
        if first:
            self.invoices[subscription_id].append(
                {
                    "id": f"inv_fake{next(self._ids):06d}",
                    "entity": "invoice",
                    "subscription_id": subscription_id,
                    "status": "issued",
                    "amount": first,
                    "amount_paid": 0,
                    "amount_due": first,
                    "payment_id": None,
                    "created_at": int(time.time()),
                    "paid_at": None,
                }
            )
        return dict(entity)

    def _plan_amount(self, plan_id: str) -> int:
        """What Razorpay charges per cycle: ``plan_amount_lookup`` (tests with a database set
        it to the saved copy of the plan, the amount the checkout snapshot) when it knows the
        plan, else the fake's plan. The fake itself never touches the database."""
        if self.plan_amount_lookup is not None:
            amount = self.plan_amount_lookup(plan_id)
            if amount is not None:
                return int(amount)
        entity = self.plans.get(plan_id) or self._default_plan(plan_id)
        return int(entity["item"]["amount"]) if entity else 0

    def fetch_subscription(self, subscription_id: str) -> JSON:
        self._record("fetch_subscription", subscription_id=subscription_id)
        return dict(self._get(subscription_id))

    def fetch_subscription_invoices(self, subscription_id: str) -> list[JSON]:
        self._record("fetch_subscription_invoices", subscription_id=subscription_id)
        self._get(subscription_id)
        return [dict(invoice) for invoice in self.invoices.get(subscription_id, [])]

    def fetch_payment(self, payment_id: str) -> JSON:
        self._record("fetch_payment", payment_id=payment_id)
        payment = self.payment_by_id.get(payment_id)
        if payment is None:
            raise RazorpayError(
                "The id provided does not exist", status_code=400, code="BAD_REQUEST_ERROR"
            )
        return dict(payment)

    def refund_payment(self, payment_id: str, *, amount: int, notes: Mapping[str, str]) -> JSON:
        self._record("refund_payment", payment_id=payment_id, amount=amount, notes=dict(notes))
        payment = self.payment_by_id.get(payment_id)
        if payment is None:
            raise RazorpayError(
                "The id provided does not exist", status_code=400, code="BAD_REQUEST_ERROR"
            )
        if payment.get("amount_refunded", 0) + amount > payment["amount"]:
            raise RazorpayError(
                "The payment has been fully refunded already",
                status_code=400,
                code="BAD_REQUEST_ERROR",
            )
        payment["amount_refunded"] = payment.get("amount_refunded", 0) + amount
        payment["refund_status"] = (
            "full" if payment["amount_refunded"] == payment["amount"] else "partial"
        )
        refund = {
            "id": f"rfnd_fake{next(self._ids):06d}",
            "entity": "refund",
            "payment_id": payment_id,
            "amount": amount,
            "notes": dict(notes),
            "status": "processed",
        }
        self.refunds.append(refund)
        return dict(refund)

    def authenticate_subscription(
        self,
        subscription_id: str,
        *,
        payment_id: str = "pay_auth000001",
        status: str = "authenticated",
        paid: bool = True,
        amount: int | None = None,
        customer_id: str | None = None,
    ) -> JSON:
        """The customer approves the mandate: the subscription becomes ``status`` and, with
        ``paid``, the approval invoice is paid by a captured ``payment_id`` (of ``amount``, by
        default the invoice amount). Without ``paid`` the payment is captured but the mandate
        isn't valid when ``status`` isn't authenticated or active."""
        entity = self._get(subscription_id)
        entity["status"] = status
        if customer_id is not None:
            entity["customer_id"] = customer_id
        invoices = self.invoices.get(subscription_id) or []
        if invoices:
            invoice = invoices[0]
            charged = invoice["amount"] if amount is None else amount
            self.payment_by_id[payment_id] = {
                "id": payment_id,
                "entity": "payment",
                "amount": charged,
                "currency": "INR",
                "status": "captured",
                "captured": True,
                "invoice_id": invoice["id"],
                "amount_refunded": 0,
                "created_at": int(time.time()),
            }
            invoice["payment_id"] = payment_id
            if paid:
                invoice.update(
                    status="paid",
                    amount_paid=charged,
                    amount_due=0,
                    paid_at=int(time.time()),
                )
        return dict(entity)

    def cancel_subscription(self, subscription_id: str, *, at_cycle_end: bool) -> JSON:
        self._record(
            "cancel_subscription", subscription_id=subscription_id, at_cycle_end=at_cycle_end
        )
        entity = self._get(subscription_id)
        if not at_cycle_end:
            entity["status"] = "cancelled"
        return dict(entity)

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: Mapping[str, str]
    ) -> JSON:
        self._record("create_order", amount=amount, currency=currency, receipt=receipt, notes=notes)
        order_id = f"order_fake{next(self._ids):06d}"
        entity = {
            "id": order_id,
            "entity": "order",
            "amount": amount,
            "amount_paid": 0,
            "amount_due": amount,
            "currency": currency,
            "receipt": receipt,
            "status": "created",
            "attempts": 0,
            "notes": dict(notes),
        }
        self.orders[order_id] = entity
        return dict(entity)

    def fetch_order(self, order_id: str) -> JSON:
        self._record("fetch_order", order_id=order_id)
        return dict(self._get_order(order_id))

    def fetch_order_payments(self, order_id: str) -> list[JSON]:
        self._record("fetch_order_payments", order_id=order_id)
        self._get_order(order_id)
        return [dict(payment) for payment in self.payments.get(order_id, [])]

    def pay_order(self, order_id: str, *, payment_id: str = "pay_fake000001") -> JSON:
        """Mark an order paid with a captured payment, as Razorpay does after Checkout."""
        order = self._get_order(order_id)
        order.update(status="paid", amount_paid=order["amount"], amount_due=0)
        order["attempts"] += 1
        payment = {
            "id": payment_id,
            "entity": "payment",
            "amount": order["amount"],
            "currency": order["currency"],
            "status": "captured",
            "order_id": order_id,
            "captured": True,
        }
        self.payments.setdefault(order_id, []).append(payment)
        self.payment_by_id[payment_id] = {**payment, "amount_refunded": 0}
        return dict(payment)

    def fail_order_payment(self, order_id: str, *, payment_id: str = "pay_failed01") -> JSON:
        """Record a failed attempt; the order stays ``attempted``."""
        order = self._get_order(order_id)
        order["status"] = "attempted"
        order["attempts"] += 1
        payment = {
            "id": payment_id,
            "entity": "payment",
            "amount": order["amount"],
            "status": "failed",
            "order_id": order_id,
        }
        self.payments.setdefault(order_id, []).append(payment)
        return dict(payment)

    def calls_to(self, name: str) -> list[dict]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def _get_order(self, order_id: str) -> JSON:
        entity = self.orders.get(order_id)
        if entity is None:
            raise RazorpayError(
                "The id provided does not exist", status_code=400, code="BAD_REQUEST_ERROR"
            )
        return entity

    def _get(self, subscription_id: str) -> JSON:
        entity = self.subscriptions.get(subscription_id)
        if entity is None:
            raise RazorpayError(
                "The id provided does not exist", status_code=400, code="BAD_REQUEST_ERROR"
            )
        return entity

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))
        if self.fail_with is not None:
            raise self.fail_with


_override: RazorpayClient | None = None


def get_razorpay_client() -> RazorpayClient:
    """The overridden client, else ``settings.BILLING_RAZORPAY_CLIENT`` (a dotted class path; test
    settings name :class:`FakeRazorpayClient` so no test reaches Razorpay), else HTTP."""
    if _override is not None:
        return _override
    client_path = getattr(settings, "BILLING_RAZORPAY_CLIENT", "")
    if client_path:
        return import_string(client_path)()
    return HttpRazorpayClient(
        key_id=settings.RAZORPAY_KEY_ID, key_secret=settings.RAZORPAY_KEY_SECRET
    )


@contextmanager
def override_razorpay_client(client: RazorpayClient) -> Iterator[RazorpayClient]:
    global _override
    previous = _override
    _override = client
    try:
        yield client
    finally:
        _override = previous


# --- Plans ----------------------------------------------------------------------------------


def plan_id_for(plan_slug: str, interval: str) -> str:
    """Razorpay plan id for a plan and interval, from ``RAZORPAY_PLAN_IDS``."""
    plan_id = (settings.RAZORPAY_PLAN_IDS or {}).get(plan_slug, {}).get(interval)
    if not plan_id:
        raise RazorpayNotConfigured(f"No Razorpay plan id configured for {plan_slug}/{interval}.")
    return plan_id


def plan_for_razorpay_plan_id(razorpay_plan_id: object) -> tuple[str, str] | None:
    """``(plan slug, interval)`` for a Razorpay plan id, or None when it is unknown.

    Looks at the ``Plan`` fields first, then the ``RazorpayPlan`` copies (so subscriptions on an
    older Razorpay plan still map to their plan), then ``RAZORPAY_PLAN_IDS``.
    """
    from .models import Plan, RazorpayPlan

    if not isinstance(razorpay_plan_id, str) or not razorpay_plan_id:
        return None
    for interval, field in (
        ("monthly", "razorpay_plan_id_monthly"),
        ("annual", "razorpay_plan_id_annual"),
    ):
        slug = Plan.objects.filter(**{field: razorpay_plan_id}).values_list("slug", flat=True)
        slug = slug.first()
        if slug is not None:
            return slug, interval
    snapshot = (
        RazorpayPlan.objects.filter(pk=razorpay_plan_id, plan__isnull=False)
        .values_list("plan_id", "interval")
        .first()
    )
    if snapshot is not None:
        return snapshot[0], snapshot[1]
    for slug, intervals in (settings.RAZORPAY_PLAN_IDS or {}).items():
        for interval, plan_id in (intervals or {}).items():
            if plan_id == razorpay_plan_id:
                return slug, interval
    return None


# --- Signatures -----------------------------------------------------------------------------


def checkout_signature_is_valid(
    *, payment_id: str, subscription_id: str, signature: str, secret: str
) -> bool:
    """Checkout (subscription mode) signs ``razorpay_payment_id|razorpay_subscription_id``."""
    if not (secret and payment_id and subscription_id):
        return False
    expected = hmac_sha256_hex(secret, f"{payment_id}|{subscription_id}".encode())
    return signature_matches(expected, signature)


def order_signature_is_valid(
    *, payment_id: str, order_id: str, signature: str, secret: str
) -> bool:
    """Checkout (order mode) signs ``razorpay_order_id|razorpay_payment_id``."""
    if not (secret and payment_id and order_id):
        return False
    expected = hmac_sha256_hex(secret, f"{order_id}|{payment_id}".encode())
    return signature_matches(expected, signature)


# --- The discounted first month (docs/contracts/billing-paid-trial.md) ---------------------
#
# Everything that depends on how Razorpay charges the discounted month is here and in
# :func:`first_paid_invoice`; the rest of the flow only sees :class:`OfferSubscription`.

MECHANISM_ADDON = "addon"
MECHANISM_OFFER_ID = "offer_id"


class OfferNotConfigured(RazorpayNotConfigured):
    """``offer_id``: no Razorpay Offer is set for the plan."""


class OfferMismatch(RazorpayError):
    """``offer_id``: Razorpay would charge another amount than the one shown; the subscription
    was cancelled."""


@dataclass(frozen=True, slots=True)
class OfferSubscription:
    entity: JSON
    mechanism: str
    first_charge_paise: int
    razorpay_offer_id: str


def offer_mechanism() -> str:
    return getattr(settings, "BILLING_OFFER_MECHANISM", MECHANISM_ADDON) or MECHANISM_ADDON


def offer_id_for(plan_slug: str) -> str:
    value = (getattr(settings, "RAZORPAY_FIRST_MONTH_OFFER_IDS", None) or {}).get(plan_slug)
    return value if isinstance(value, str) else ""


def offer_available_for(plan_slug: str) -> bool:
    """Whether the configured mechanism can sell ``plan_slug`` at a discount."""
    return offer_mechanism() == MECHANISM_ADDON or bool(offer_id_for(plan_slug))


def offer_starts_later() -> bool:
    """``addon`` starts the plan after the discounted month; ``offer_id`` starts it now."""
    return offer_mechanism() == MECHANISM_ADDON


def create_first_month_offer_subscription(
    *,
    plan_id: str,
    plan_slug: str,
    total_count: int,
    notes: Mapping[str, str],
    list_price_paise: int,
    discount_percent: int,
    first_charge_paise: int,
    first_period_end: datetime,
    recurring_charge_paise: int,
) -> OfferSubscription:
    """Create a Razorpay subscription whose approval charges ``first_charge_paise`` (the
    discounted first month, GST-inclusive) and whose plan amount is charged from
    ``first_period_end`` (``addon``) or from the second cycle (``offer_id``).

    Razorpay's own emails are off (``customer_notify`` 0): its hosted page and emails describe
    the approval as the plan amount "billed for this month", which isn't what the customer pays.
    UpChatz's own dialog and emails state the amounts."""
    client = get_razorpay_client()
    mechanism = offer_mechanism()
    if mechanism == MECHANISM_OFFER_ID:
        offer_id = offer_id_for(plan_slug)
        if not offer_id:
            raise OfferNotConfigured(f"No Razorpay offer is set for {plan_slug}.")
        entity = client.create_subscription(
            plan_id=plan_id,
            total_count=total_count,
            notes=notes,
            offer_id=offer_id,
            customer_notify=False,
        )
        subscription_id = entity.get("id")
        charged = _first_cycle_amount(client, entity)
        if charged is not None and charged != first_charge_paise:
            logger.error(
                "Razorpay offer %s for %s charges %s paise, expected %s; subscription cancelled",
                offer_id,
                plan_slug,
                charged,
                first_charge_paise,
            )
            if isinstance(subscription_id, str) and subscription_id:
                try:
                    client.cancel_subscription(subscription_id, at_cycle_end=False)
                except RazorpayError as exc:
                    logger.warning("Could not cancel %s: %s", subscription_id, exc)
            raise OfferMismatch("The Razorpay offer doesn't match the discount.")
        return OfferSubscription(entity, MECHANISM_OFFER_ID, first_charge_paise, offer_id)

    percent_label = f"{discount_percent}%"
    entity = client.create_subscription(
        plan_id=plan_id,
        total_count=total_count,
        notes=notes,
        start_at=int(first_period_end.timestamp()),
        addons=[
            {
                "item": {
                    "name": f"First month at {percent_label} off",
                    "amount": first_charge_paise,
                    "currency": "INR",
                }
            }
        ],
        customer_notify=False,
    )
    return OfferSubscription(entity, MECHANISM_ADDON, first_charge_paise, "")


def _first_cycle_amount(client, entity: JSON) -> int | None:
    """What Razorpay will charge for the first cycle of an ``offer_id`` subscription, when it
    says so before approval (an invoice, or an amount on the subscription); else None."""
    subscription_id = entity.get("id")
    if isinstance(subscription_id, str) and subscription_id:
        for invoice in client.fetch_subscription_invoices(subscription_id):
            amount = invoice.get("amount")
            if isinstance(amount, int) and not isinstance(amount, bool):
                return amount
    for key in ("amount", "first_amount"):
        amount = entity.get(key)
        if isinstance(amount, int) and not isinstance(amount, bool):
            return amount
    return None


@dataclass(frozen=True, slots=True)
class FirstPayment:
    payment_id: str
    amount_paise: int
    invoice_id: str
    created_at: int | None = None  # unix seconds, when Razorpay says


def first_paid_invoice(subscription_id: str) -> FirstPayment | None:
    """The subscription's first paid invoice with a captured payment (the add-on paid at
    approval, or the first cycle with an offer); None while there is none. Raises
    ``RazorpayError`` when Razorpay can't be reached."""
    client = get_razorpay_client()
    paid = [
        invoice
        for invoice in client.fetch_subscription_invoices(subscription_id)
        if invoice.get("status") == "paid" and invoice.get("payment_id")
    ]
    paid.sort(key=lambda invoice: (invoice.get("paid_at") or 0, invoice.get("created_at") or 0))
    for invoice in paid:
        payment_id = str(invoice["payment_id"])[:64]
        payment = client.fetch_payment(payment_id)
        if payment.get("status") != "captured":
            continue
        amount = invoice.get("amount_paid")
        if isinstance(amount, bool) or not isinstance(amount, int):
            continue
        return FirstPayment(payment_id, amount, str(invoice.get("id") or "")[:64])
    return None


def captured_payment(payment_id: str) -> JSON | None:
    """The payment when it is captured, else None."""
    payment = get_razorpay_client().fetch_payment(payment_id)
    return payment if payment.get("status") == "captured" else None
