"""Promo codes for UpChatz's own plans (docs/contracts/billing-promo-codes.md): who may use a
code, what it takes off, the hold on a use while a customer pays, and the record of each use.

``services`` runs the checkout and the fulfilment and calls in here. Rows are locked in one order
everywhere: (billing order, then) subscription, then promo code. A hold is only written while its
code is locked, so two workspaces can't both take the last use.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.db.models import Case, Count, Exists, F, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from common.exceptions import Conflict

from . import invoices, prices
from .invoices import GstBreakdown
from .models import (
    BillingOrder,
    BillingProfile,
    BillingProvider,
    Invoice,
    PaymentMode,
    Plan,
    PromoCode,
    PromoHold,
    PromoRedemption,
    Subscription,
    normalise_promo_code,
)
from .razorpay import RazorpayError

logger = logging.getLogger(__name__)

# How long a checkout keeps a use of a limited code.
HOLD_TTL = timedelta(minutes=30)
# Razorpay refuses smaller orders.
MIN_AMOUNT_PAISE = 100
# Codes are sold for one monthly period only.
INTERVAL = Subscription.Interval.MONTHLY
# Longest input that is normalised at all; a real code is at most 32 characters.
MAX_INPUT_LENGTH = 100


class PromoCodeInvalid(Conflict):
    """Unknown, badly formed, turned off or not started: one answer, so nothing is revealed."""

    default_code = "promo_code_invalid"
    default_detail = "This promo code isn't valid. Check it and try again."


class PromoCodeNotApplicable(Conflict):
    default_code = "promo_code_not_applicable"
    default_detail = "Promo codes work only when you pay once for one month."


class PromoCodeExpired(Conflict):
    default_code = "promo_code_expired"
    default_detail = "This promo code has expired."


class PromoCodeAlreadyUsed(Conflict):
    default_code = "promo_code_already_used"
    default_detail = "This workspace has already used a promo code. Each workspace can use one."


class PromoCodeNewCustomersOnly(Conflict):
    default_code = "promo_code_new_customers_only"
    default_detail = "Promo codes are for new customers, and this workspace has paid before."


class PromoCodeUsedUp(Conflict):
    default_code = "promo_code_used_up"
    default_detail = "This promo code has reached its limit."


class PromoCodeWrongPlan(Conflict):
    default_code = "promo_code_wrong_plan"
    default_detail = "This promo code doesn't work for this plan."
    no_plan_detail = "This promo code doesn't work for any plan you can buy right now."


class AlreadyPaid(Conflict):
    """The open discounted order turned out to be paid; its plan has just been activated."""

    default_code = "already_paid"
    default_detail = "Your payment has already gone through and your plan is active."


# --- Money ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscountedPrice:
    """Integer paise. ``list``, ``discount`` and ``subtotal`` are before GST; ``amount_paise`` is
    what is charged."""

    percent: int
    list_price_paise: int
    discount_paise: int
    gst: GstBreakdown

    @property
    def subtotal_paise(self) -> int:
        return self.gst.subtotal_paise

    @property
    def amount_paise(self) -> int:
        return self.gst.total_paise

    @property
    def chargeable(self) -> bool:
        return self.amount_paise >= MIN_AMOUNT_PAISE


def discount_for(list_price_paise: int, percent: int) -> int:
    """``percent`` of the price, to the nearest paisa (half up): the discount's only rounding."""
    value = Decimal(list_price_paise) * percent / 100
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def discounted_price(
    list_price_paise: int, percent: int, *, buyer_state_code: str
) -> DiscountedPrice:
    discount = discount_for(list_price_paise, percent)
    gst = invoices.compute_gst(
        list_price_paise - discount,
        buyer_state_code=buyer_state_code,
        seller_state_code=settings.BILLING_SELLER_STATE_CODE,
        rate_percent=prices.gst_rate_percent(),
    )
    return DiscountedPrice(percent, list_price_paise, discount, gst)


# --- Rules ----------------------------------------------------------------------------------


def has_ever_paid(workspace) -> bool:
    """Whether the workspace ever paid UpChatz for a plan, on any gateway and in any mode. A
    trial isn't a payment; a cancelled or lapsed paid plan is."""
    return (
        Subscription.objects.filter(workspace=workspace)
        .filter(~Q(provider="") | Q(activated_at__isnull=False))
        .exists()
        or BillingOrder.objects.filter(
            workspace=workspace, status=BillingOrder.Status.PAID
        ).exists()
        or Invoice.objects.filter(workspace=workspace).exists()
    )


def uses_taken(promo: PromoCode, *, workspace=None, now: datetime | None = None) -> int:
    """Confirmed uses plus the unexpired holds of other workspaces than ``workspace``."""
    holds = promo.holds.filter(expires_at__gt=now or timezone.now())
    if workspace is not None:
        holds = holds.exclude(workspace=workspace)
    return promo.redemptions.count() + holds.count()


def allows_plan(promo: PromoCode, plan: Plan) -> bool:
    chosen = set(promo.plans.values_list("pk", flat=True))
    return not chosen or plan.pk in chosen


def eligible_plans(chosen: Iterable[Plan]) -> list[Plan]:
    """The plans on sale that a code restricted to ``chosen`` (none: every plan) works for, with
    their saved Razorpay prices loaded."""
    slugs = [plan.pk for plan in chosen]
    plans = Plan.objects.filter(is_active=True).order_by("sort_order", "slug")
    return prices.prefetch(plans.filter(pk__in=slugs) if slugs else plans)


def validate(
    code: str,
    *,
    workspace,
    plan: Plan | None = None,
    interval: str = INTERVAL,
    payment_mode: str = PaymentMode.ONE_TIME,
    lock: bool = False,
) -> PromoCode:
    """The code's row when ``workspace`` may use it, else the contract's error, checked in the
    contract's order. With ``lock`` the row is locked first; the caller must already hold the
    workspace's subscription."""
    promo = None
    if len(code) <= MAX_INPUT_LENGTH:
        rows = PromoCode.objects.select_for_update() if lock else PromoCode.objects
        # Anything badly formed can't match: the database only holds well-formed codes.
        promo = rows.filter(code=normalise_promo_code(code)).first()
    now = timezone.now()  # after waiting for the lock
    if (
        promo is None
        or not promo.is_active
        or (promo.valid_from is not None and promo.valid_from > now)
    ):
        raise PromoCodeInvalid()
    if (
        settings.BILLING_PROVIDER != BillingProvider.RAZORPAY
        or payment_mode != PaymentMode.ONE_TIME
        or interval != INTERVAL
    ):
        raise PromoCodeNotApplicable()
    if promo.valid_until is not None and promo.valid_until <= now:
        raise PromoCodeExpired()
    if PromoRedemption.objects.filter(workspace=workspace).exists():
        raise PromoCodeAlreadyUsed()
    if has_ever_paid(workspace):
        raise PromoCodeNewCustomersOnly()
    if promo.max_uses is not None and (
        uses_taken(promo, workspace=workspace, now=now) >= promo.max_uses
    ):
        raise PromoCodeUsedUp()
    if plan is not None and not allows_plan(promo, plan):
        raise PromoCodeWrongPlan()
    return promo


def quote(code: str, *, workspace) -> dict:
    """``PromoCodeQuote``: what the code would do for this workspace. Writes nothing."""
    promo = validate(code, workspace=workspace)
    profile = BillingProfile.objects.filter(workspace=workspace).first()
    state_code = profile.state_code if profile is not None else ""
    plans = []
    for plan in eligible_plans(promo.plans.all()):
        list_price = plan.price_paise(INTERVAL)
        if list_price is None:
            continue
        price = discounted_price(list_price, promo.percent_off, buyer_state_code=state_code)
        if not price.chargeable:
            continue
        plans.append(
            {
                "plan_id": plan.slug,
                "list_price_paise": price.list_price_paise,
                "discount_paise": price.discount_paise,
                "price_paise": price.subtotal_paise,
                "amount_paise": price.amount_paise,
            }
        )
    if not plans:
        raise PromoCodeWrongPlan(PromoCodeWrongPlan.no_plan_detail)
    return {
        "code": promo.code,
        "percent_off": promo.percent_off,
        "interval": INTERVAL,
        "payment_mode": PaymentMode.ONE_TIME,
        "plans": plans,
    }


# --- Checkout -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reservation:
    """A use held for one checkout, with the price it was offered at."""

    promo: PromoCode
    price: DiscountedPrice
    expires_at: datetime


def _hold(workspace, promo: PromoCode) -> datetime:
    expires_at = timezone.now() + HOLD_TTL
    PromoHold.objects.update_or_create(
        workspace=workspace, defaults={"promo_code": promo, "expires_at": expires_at}
    )
    return expires_at


def reserve(
    code: str, *, workspace, plan: Plan, list_price_paise: int, buyer_state_code: str
) -> Reservation:
    """First half of a checkout: check the code and hold a use of it. Call it in a transaction
    that holds the workspace's subscription."""
    promo = validate(code, workspace=workspace, plan=plan, lock=True)
    price = discounted_price(list_price_paise, promo.percent_off, buyer_state_code=buyer_state_code)
    if not price.chargeable:
        raise PromoCodeWrongPlan()
    return Reservation(promo, price, _hold(workspace, promo))


def open_order(workspace, plan: Plan, reservation: Reservation) -> BillingOrder | None:
    """The workspace's unpaid order for the same code, plan and amounts."""
    price = reservation.price
    return (
        BillingOrder.objects.filter(
            workspace=workspace,
            provider=BillingProvider.RAZORPAY,
            status=BillingOrder.Status.CREATED,
            plan=plan,
            interval=INTERVAL,
            promo_code=reservation.promo,
            discount_percent=price.percent,
            list_price_paise=price.list_price_paise,
            discount_paise=price.discount_paise,
            amount_paise=price.amount_paise,
        )
        .order_by("-created_at")
        .first()
    )


def confirm(reservation: Reservation, *, workspace, plan: Plan, order_id: str) -> BillingOrder:
    """Second half of a checkout, after Razorpay created ``order_id``: check the code again, renew
    the hold and store the order at the reserved price. Call it in a transaction that holds the
    workspace's subscription.

    When another checkout of the workspace stored the same order meanwhile, that one is returned
    and ``order_id``, which nobody has seen, is dropped: one discounted order is enough.
    """
    promo = validate(reservation.promo.code, workspace=workspace, plan=plan, lock=True)
    _hold(workspace, promo)
    existing = open_order(workspace, plan, reservation)
    if existing is not None:
        return existing
    price = reservation.price
    return BillingOrder.objects.create(
        workspace=workspace,
        provider=BillingProvider.RAZORPAY,
        order_id=order_id,
        plan=plan,
        interval=INTERVAL,
        amount_paise=price.amount_paise,
        promo_code=promo,
        discount_percent=price.percent,
        list_price_paise=price.list_price_paise,
        discount_paise=price.discount_paise,
    )


def release_hold(workspace, reservation: Reservation | None = None) -> None:
    """Free the workspace's held use. With ``reservation``, only when no newer checkout of the
    workspace has renewed the hold since."""
    holds = PromoHold.objects.filter(workspace=workspace)
    if reservation is not None:
        holds = holds.filter(expires_at=reservation.expires_at)
    holds.delete()


# --- Payment --------------------------------------------------------------------------------


def record_payment(order: BillingOrder, *, paid_at: datetime) -> None:
    """Count a paid order as a use of its code and free the hold. Part of the transaction that
    marks the order paid, which holds the order and the subscription.

    The customer has paid, so nothing here may stop the fulfilment: a code that expired, was
    turned off or filled up since is still counted, and a workspace that already used a code gets
    its plan without a second use. Both are logged and shown in the admin.
    """
    PromoHold.objects.filter(workspace_id=order.workspace_id).delete()
    if order.promo_code_id is None:
        return
    promo = PromoCode.objects.select_for_update().filter(pk=order.promo_code_id).first()
    if promo is None or (
        PromoRedemption.objects.filter(
            Q(workspace_id=order.workspace_id) | Q(billing_order=order)
        ).exists()
    ):
        logger.warning(
            "Discounted order %s of workspace %s was paid but doesn't count as a promo code use: "
            "the workspace had already used one",
            order.order_id,
            order.workspace_id,
        )
        return
    try:
        with transaction.atomic():
            PromoRedemption.objects.create(
                promo_code=promo,
                workspace_id=order.workspace_id,
                billing_order=order,
                plan_id=order.plan_id,
                list_price_paise=order.list_price_paise,
                discount_paise=order.discount_paise,
                amount_paise=order.amount_paise,
                redeemed_at=paid_at,
            )
    except IntegrityError:
        logger.exception("Could not record the promo code use of order %s", order.order_id)
        return
    now = timezone.now()
    over_limit = promo.max_uses is not None and promo.redemptions.count() > promo.max_uses
    ended = promo.valid_until is not None and promo.valid_until <= now
    if over_limit or ended or not promo.is_active:
        logger.warning(
            "Order %s was paid with promo code %s after it %s; the use was counted",
            order.order_id,
            promo.pk,
            "reached its limit" if over_limit else "ended" if ended else "was turned off",
        )


@dataclass(frozen=True, slots=True)
class InvoiceAmounts:
    gst: GstBreakdown
    list_price_paise: int
    discount_paise: int


def invoice_amounts(order: BillingOrder, *, gst_args: dict) -> InvoiceAmounts:
    """Invoice amounts for a paid discounted order. The total is always what was charged, and
    list price - discount = subtotal.

    Normally that is the order's own list price and discount plus GST. If the GST setting or the
    buyer's state changed since checkout, GST may no longer add up to the amount paid. A
    difference of a paisa or two (CGST + SGST against IGST) goes into the tax; otherwise the
    subtotal is worked back from the amount paid and the discount keeps its share of it.
    """
    subtotal, paid = order.subtotal_paise, order.amount_paise
    gst = invoices.compute_gst(subtotal, **gst_args)
    difference = paid - gst.total_paise
    if difference and gst.rate_percent and abs(difference) <= 2:
        tax = paid - subtotal
        cgst = tax // 2 if gst.intra_state else 0
        sgst = tax - cgst if gst.intra_state else 0
        igst = 0 if gst.intra_state else tax
        gst = GstBreakdown(subtotal, cgst, sgst, igst, gst.rate_percent, gst.intra_state)
    if gst.total_paise == paid:
        return InvoiceAmounts(gst, order.list_price_paise, order.discount_paise)
    logger.warning("GST changed between checkout and payment of order %s", order.order_id)
    gst = invoices.breakdown_for_total(paid, **gst_args)
    share = Decimal(gst.subtotal_paise) * order.discount_paise / subtotal
    discount = int(share.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return InvoiceAmounts(gst, gst.subtotal_paise + discount, discount)


# --- Admin ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlanPreview:
    """What a code does to one plan's first month; ``problem`` says why there is no price."""

    plan: Plan
    price: DiscountedPrice | None
    problem: str = ""


def load_prices() -> None:
    """Fetch the monthly prices of the plans on sale that aren't saved yet."""
    for plan in eligible_plans(()):
        plan.price_paise(INTERVAL)


def preview(percent: int, chosen: Iterable[Plan]) -> list[PlanPreview]:
    """The discounted first month of every plan the code works for. Never raises for a missing
    price or an unreachable Razorpay."""
    seller_state = settings.BILLING_SELLER_STATE_CODE
    rows = []
    for plan in eligible_plans(chosen):
        try:
            snapshot = prices.razorpay_plan(plan, INTERVAL)
        except prices.PlanPriceNotConfigured:
            rows.append(PlanPreview(plan, None, "This plan has no monthly price."))
            continue
        except RazorpayError:
            rows.append(
                PlanPreview(plan, None, "Razorpay couldn't be reached. Reload in a minute.")
            )
            continue
        price = discounted_price(
            prices.base_price_paise(snapshot.amount_paise), percent, buyer_state_code=seller_state
        )
        rows.append(PlanPreview(plan, price))
    return rows


class PromoStatus(models.TextChoices):
    """Where a code stands, as the admin shows it."""

    ACTIVE = "active", "Active"
    SCHEDULED = "scheduled", "Scheduled"
    EXPIRED = "expired", "Expired"
    USED_UP = "used_up", "Used up"
    OFF = "off", "Off"


# Orders that can never be paid any more. Razorpay can't cancel an order, so an unpaid one counts.
DEAD_ORDER_STATUSES = (BillingOrder.Status.FAILED, BillingOrder.Status.EXPIRED)


def _count(queryset: models.QuerySet) -> Coalesce:
    counted = (
        queryset.filter(promo_code=OuterRef("pk"))
        .order_by()
        .values("promo_code")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(counted), 0)


def with_admin_state(queryset: models.QuerySet) -> models.QuerySet:
    """Codes with ``use_count``, ``status``, ``is_locked`` (the code and percentage may not
    change any more) and ``is_deletable``, all in one query."""
    now = timezone.now()
    orders = BillingOrder.objects.filter(promo_code=OuterRef("pk"))
    holds = PromoHold.objects.filter(promo_code=OuterRef("pk"), expires_at__gt=now)
    boolean = models.BooleanField()
    return (
        queryset.annotate(
            use_count=_count(PromoRedemption.objects.all()),
            has_holds=Exists(holds),
            has_orders=Exists(orders),
            has_live_orders=Exists(orders.exclude(status__in=DEAD_ORDER_STATUSES)),
        )
        .annotate(
            is_locked=Case(
                When(Q(use_count__gt=0) | Q(has_holds=True) | Q(has_live_orders=True), then=True),
                default=False,
                output_field=boolean,
            ),
            status=Case(
                When(is_active=False, then=Value(PromoStatus.OFF)),
                When(valid_until__lte=now, then=Value(PromoStatus.EXPIRED)),
                When(
                    max_uses__isnull=False,
                    use_count__gte=F("max_uses"),
                    then=Value(PromoStatus.USED_UP),
                ),
                When(valid_from__gt=now, then=Value(PromoStatus.SCHEDULED)),
                default=Value(PromoStatus.ACTIVE),
                output_field=models.CharField(),
            ),
        )
        .annotate(
            is_deletable=Case(
                When(is_locked=False, has_orders=False, then=True),
                default=False,
                output_field=boolean,
            )
        )
    )


def paid_without_use() -> models.QuerySet:
    """Paid discounted orders that didn't count as a use (:func:`record_payment`)."""
    return BillingOrder.objects.filter(
        status=BillingOrder.Status.PAID,
        promo_code__isnull=False,
        promo_redemption__isnull=True,
    )
