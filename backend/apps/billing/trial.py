"""The paid trial and its first-month offer (docs/contracts/billing-paid-trial.md).

A new workspace starts ``awaiting_payment``. Paying for the trial (a one-time Razorpay order of
``kind=trial``) records a :class:`TrialPurchase` with a copy of the trial settings and starts a
``trialing`` subscription; the purchase then entitles the workspace to a discounted first month
of a monthly plan (:mod:`apps.billing.autopay`). One trial per business: the workspace, its
owners' accounts and emails, and its WhatsApp numbers are checked.

Locks are taken in the order billing order -> subscription -> trial purchase (fulfilment) and
auto-pay checkout -> subscription -> trial purchase (the offer's confirmation).
"""

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.tenants.models import Membership
from apps.whatsapp.models import PhoneNumber
from common.exceptions import Conflict
from common.roles import Role

from . import invoices, prices, promo_codes, razorpay, services
from .models import (
    BillingOrder,
    BillingProvider,
    PaymentMode,
    Plan,
    Subscription,
    TrialPurchase,
    TrialSettings,
)

logger = logging.getLogger(__name__)

Status = Subscription.Status
OrderStatus = BillingOrder.Status
# Razorpay refuses smaller amounts.
MIN_AMOUNT_PAISE = promo_codes.MIN_AMOUNT_PAISE


class TrialAlreadyUsed(Conflict):
    default_code = "trial_already_used"
    default_detail = "This business has already had a trial. Choose a plan to continue."


class TrialNotAvailable(Conflict):
    default_code = "trial_not_available"
    default_detail = "The trial can't be bought for this workspace right now."


# --- Settings -------------------------------------------------------------------------------


def trial_settings() -> TrialSettings:
    """The one settings row, created with the defaults on first use."""
    row = TrialSettings.objects.filter(pk=1).first()
    if row is None:
        row, _ = TrialSettings.objects.get_or_create(pk=1)
    return row


def trial_plan() -> Plan:
    return services.trial_plan()


def trial_amount_paise(price_paise: int, buyer_state_code: str) -> int:
    """The trial price with GST (when GST is on) at the buyer's state."""
    return invoices.compute_gst(
        price_paise,
        buyer_state_code=buyer_state_code,
        seller_state_code=settings.BILLING_SELLER_STATE_CODE,
        rate_percent=prices.gst_rate_percent(),
    ).total_paise


def trial_description(days: int, plan: Plan) -> str:
    return f"{days}-day trial of the {plan.name} plan"


def public_trial() -> dict | None:
    """``public-plans.trial``: null when the trial isn't on sale. The amount is at the seller's
    own state (display only)."""
    row = trial_settings()
    if not row.trial_on_sale:
        return None
    return {
        "price_paise": row.trial_price_paise,
        "amount_paise": trial_amount_paise(
            row.trial_price_paise, settings.BILLING_SELLER_STATE_CODE
        ),
        "days": row.trial_days,
        "first_month_discount_percent": row.first_month_discount_percent,
        "offer_days_after_trial": row.offer_days_after_trial,
    }


# --- Once per business ----------------------------------------------------------------------


def normalise_number(value: str) -> str:
    """``+<digits>`` of a displayed phone number ("+91 98765 43210" -> "+919876543210")."""
    digits = re.sub(r"\D", "", value or "")
    return f"+{digits}" if digits else ""


def _number(phone_e164: str, display: str) -> str:
    return normalise_number(phone_e164) or normalise_number(display)


def workspace_numbers(workspace) -> list[str]:
    """The E.164 numbers connected to the workspace (any registration state)."""
    found = []
    for e164, display in PhoneNumber.objects.filter(workspace=workspace).values_list(
        "phone_e164", "display_phone_number"
    ):
        number = _number(e164, display)
        if number and number not in found:
            found.append(number)
    return found


def _owners(workspace) -> list:
    return [
        membership.user
        for membership in Membership.objects.filter(workspace=workspace, role=Role.OWNER)
        .select_related("user")
        .order_by("created_at")
    ]


def numbers_taken(workspace, numbers: list[str], *, exclude_purchase=None) -> bool:
    """Whether one of ``numbers`` is on another trial purchase's list, or is connected now to
    another workspace that bought the trial."""
    if not numbers:
        return False
    in_lists = Q()
    for number in numbers:
        in_lists |= Q(whatsapp_numbers__contains=[number])
    purchases = TrialPurchase.objects.filter(in_lists)
    if exclude_purchase is not None:
        purchases = purchases.exclude(pk=exclude_purchase.pk)
    if purchases.exists():
        return True
    others = PhoneNumber.objects.exclude(workspace=workspace).filter(
        workspace__billing_trial_purchase__isnull=False
    )
    if others.filter(phone_e164__in=numbers).exists():
        return True
    wanted = set(numbers)
    return any(
        _number(e164, display) in wanted
        for e164, display in others.filter(phone_e164="")
        .values_list("phone_e164", "display_phone_number")
        .iterator()
    )


def used_by_business(workspace) -> bool:
    """Whether this workspace, one of its owners (account or email) or one of its WhatsApp
    numbers already had a paid trial, in any workspace (deleted ones included)."""
    purchases = TrialPurchase.objects.all()
    if purchases.filter(workspace_id_copy=workspace.pk).exists():
        return True
    owners = _owners(workspace)
    emails = [owner.email.lower() for owner in owners if owner.email]
    if purchases.filter(Q(owner__in=owners) | Q(owner_email__in=emails)).exists():
        return True
    return numbers_taken(workspace, workspace_numbers(workspace))


def offer_numbers_ok(workspace, purchase: TrialPurchase) -> bool:
    """The first-month offer is refused when a WhatsApp number connected now belongs to another
    business's trial (a number connected only after the trial was bought)."""
    return not numbers_taken(workspace, workspace_numbers(workspace), exclude_purchase=purchase)


def remember_numbers(purchase: TrialPurchase, workspace) -> None:
    """Add the numbers connected now to the purchase's list (the caller holds its lock)."""
    numbers = list(purchase.whatsapp_numbers or [])
    added = [number for number in workspace_numbers(workspace) if number not in numbers]
    if added:
        purchase.whatsapp_numbers = numbers + added
        purchase.save(update_fields=["whatsapp_numbers", "updated_at"])


def lock_business(workspace) -> None:
    """Serialise trial fulfilment per owner email and WhatsApp number (transaction-scoped
    Postgres advisory locks, taken in sorted order), so two workspaces of one business paying at
    the same moment can't both start a trial."""
    keys = sorted(
        {f"trial-owner:{owner.email.lower()}" for owner in _owners(workspace) if owner.email}
        | {f"trial-number:{number}" for number in workspace_numbers(workspace)}
    )
    if not keys:
        return
    with connection.cursor() as cursor:
        for key in keys:
            digest = hashlib.sha256(key.encode()).digest()[:8]
            cursor.execute(
                "SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(digest, "big", signed=True)]
            )


# --- Checkout -------------------------------------------------------------------------------


def _check_can_buy(workspace, subscription: Subscription, row: TrialSettings) -> None:
    if TrialPurchase.objects.filter(workspace=workspace).exists() or used_by_business(workspace):
        raise TrialAlreadyUsed()
    if not row.trial_on_sale or subscription.status != Status.AWAITING_PAYMENT:
        raise TrialNotAvailable()


def _open_trial_order(workspace, snapshot: dict) -> BillingOrder | None:
    return (
        BillingOrder.objects.filter(
            workspace=workspace,
            kind=BillingOrder.Kind.TRIAL,
            provider=BillingProvider.RAZORPAY,
            status=OrderStatus.CREATED,
            **snapshot,
        )
        .order_by("-created_at")
        .first()
    )


def _reusable_trial_order(workspace, snapshot: dict) -> BillingOrder | None:
    """The open unpaid trial order with the same amounts while Razorpay says it is unpaid. A
    paid one is fulfilled and ``AlreadyPaid`` raised; one Razorpay doesn't know is dropped."""
    order = _open_trial_order(workspace, snapshot)
    if order is None:
        return None
    try:
        client = razorpay.get_razorpay_client()
        status = client.fetch_order(order.order_id).get("status")
        captured = (
            services._captured_payment_ids(client, order.order_id) if status == "paid" else []
        )
    except razorpay.RazorpayError as exc:
        if exc.status_code in (400, 404):
            logger.warning("Razorpay doesn't know trial order %s; creating another", order.order_id)
            BillingOrder.objects.filter(pk=order.pk, status=OrderStatus.CREATED).update(
                status=OrderStatus.FAILED, updated_at=timezone.now()
            )
            return None
        logger.error("Could not fetch Razorpay order %s: %s", order.order_id, exc)
        raise services.BillingUnavailable() from exc
    if status != "paid":
        return order
    services.fulfil_order(order.order_id, payment_id=captured[0] if captured else order.order_id)
    raise promo_codes.AlreadyPaid()


def start_trial_checkout(*, workspace) -> dict:
    """``POST trial/checkout/``: a Razorpay order for the trial at today's settings, or the
    workspace's open one (two tabs, double clicks). Returns the ``CheckoutSession``."""
    row = trial_settings()
    _check_can_buy(workspace, services.get_subscription(workspace), row)
    profile = services.get_billing_profile(workspace)
    if not profile.is_complete:
        raise services.BillingProfileRequired()
    plan = trial_plan()
    amount = trial_amount_paise(row.trial_price_paise, profile.state_code)
    if amount < MIN_AMOUNT_PAISE:
        raise TrialNotAvailable()
    snapshot = {
        "plan": plan,
        "interval": Subscription.Interval.MONTHLY,
        "amount_paise": amount,
        "trial_price_paise": row.trial_price_paise,
        "trial_days": row.trial_days,
        "trial_discount_percent": row.first_month_discount_percent,
        "trial_offer_days_after_trial": row.offer_days_after_trial,
    }
    order = _reusable_trial_order(workspace, snapshot)
    if order is None:
        order_id = services._create_razorpay_order(
            workspace=workspace,
            plan=plan,
            interval=Subscription.Interval.MONTHLY,
            amount_paise=amount,
            notes={"kind": "trial", "trial_days": str(row.trial_days)},
        )
        with transaction.atomic():
            subscription = services.get_subscription(workspace, for_update=True)
            _check_can_buy(workspace, subscription, row)
            # Another tab stored the same order meanwhile: keep that one (this order id was never
            # shown to anyone, so it can't be paid).
            order = _open_trial_order(workspace, snapshot) or BillingOrder.objects.create(
                workspace=workspace,
                kind=BillingOrder.Kind.TRIAL,
                provider=BillingProvider.RAZORPAY,
                order_id=order_id,
                **snapshot,
            )
    description = f"UpChatz {trial_description(order.trial_days, plan)}"
    return {
        "provider": BillingProvider.RAZORPAY,
        "payment_mode": PaymentMode.ONE_TIME,
        "name": services.CHECKOUT_NAME,
        "description": description,
        "prefill": {"name": profile.legal_name, "email": profile.email},
        "key_id": settings.RAZORPAY_KEY_ID,
        "subscription_id": None,
        "order_id": order.order_id,
        "payment_session_id": None,
        "mode": None,
        "amount_paise": order.amount_paise,
        "terms": None,
    }


# --- Fulfilment -----------------------------------------------------------------------------


def fulfil_trial_order(order: BillingOrder, *, payment_id: str, paid_at: datetime | None) -> None:
    """Apply a paid trial order. Runs inside ``services.fulfil_order``'s transaction, which
    holds the order row; locks the subscription, then the purchase.

    The first payment starts the trial. A second one (another tab, a late webhook, or a
    workspace that has meanwhile started a plan) is marked paid and refunded in full."""
    now = timezone.now()
    paid_at = paid_at or now
    subscription = services.get_subscription(order.workspace, for_update=True)
    existing = (
        TrialPurchase.objects.select_for_update().filter(workspace_id=order.workspace_id).first()
    )
    order.status = OrderStatus.PAID
    order.paid_at = paid_at
    order.payment_id = payment_id
    reason = None
    if existing is not None:
        reason = "already has a trial"
    elif subscription.status != Status.AWAITING_PAYMENT:
        reason = f"is {subscription.status}"
    else:
        # Once per business, checked again now that the money is in: another workspace of the
        # same owner or number may have been paid since checkout.
        lock_business(order.workspace)
        if used_by_business(order.workspace):
            reason = "belongs to a business that already had a trial"
    if reason is not None:
        logger.warning(
            "Trial order %s of workspace %s was paid but the workspace %s; refunding it",
            order.order_id,
            order.workspace_id,
            reason,
        )
        order.save()
        transaction.on_commit(partial(_queue_refund, order.pk))
        return

    trial_ends_at = paid_at + timedelta(days=order.trial_days)
    owners = _owners(order.workspace)
    owner = owners[0] if owners else None
    purchase = TrialPurchase.objects.create(
        workspace=order.workspace,
        workspace_id_copy=order.workspace_id,
        owner=owner,
        owner_email=(owner.email or "").lower() if owner else "",
        billing_order=order,
        price_paise=order.trial_price_paise,
        amount_paise=order.amount_paise,
        trial_days=order.trial_days,
        discount_percent=order.trial_discount_percent,
        offer_days_after_trial=order.trial_offer_days_after_trial,
        trial_started_at=paid_at,
        trial_ends_at=trial_ends_at,
        offer_ends_at=trial_ends_at + timedelta(days=order.trial_offer_days_after_trial),
        whatsapp_numbers=workspace_numbers(order.workspace),
    )
    subscription.plan = order.plan
    subscription.interval = Subscription.Interval.MONTHLY
    subscription.status = Status.TRIALING
    subscription.trial_ends_at = trial_ends_at
    subscription.current_period_start = paid_at
    subscription.current_period_end = None
    subscription.cancel_at_period_end = False
    subscription.save()
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment_id,
        payment_provider=order.provider,
        issued_at=paid_at,
        period_start=paid_at,
        period_end=trial_ends_at,
        amount_paid_paise=order.amount_paise,
        description=trial_description(order.trial_days, order.plan),
    )
    order.period_start = paid_at
    order.period_end = trial_ends_at
    order.save()
    transaction.on_commit(partial(queue_trial_started_emails, purchase.pk))


def _queue_refund(order_pk) -> None:
    from .tasks import refund_trial_order

    try:
        refund_trial_order.delay(str(order_pk))
    except Exception:  # the reconcile task refunds it later
        logger.exception("Could not queue the refund of trial order %s", order_pk)


def refund_trial_order(order_pk) -> bool:
    """Refund a paid trial order that didn't start a trial, once. Returns True when a refund was
    made (or found already made)."""
    with transaction.atomic():
        order = (
            BillingOrder.objects.select_for_update()
            .filter(pk=order_pk, kind=BillingOrder.Kind.TRIAL, status=OrderStatus.PAID)
            .first()
        )
        if order is None or order.refund_id or hasattr_purchase(order):
            return False
        if not order.payment_id.startswith("pay_"):
            logger.error(
                "Trial order %s must be refunded by hand: no Razorpay payment id is known (%r)",
                order.order_id,
                order.payment_id,
            )
            return False
        refund_id = refund_in_full(
            order.payment_id,
            order.amount_paise,
            notes={"reason": "duplicate_trial", "order_id": order.order_id},
        )
        order.refund_id = refund_id[:64]
        order.save(update_fields=["refund_id", "updated_at"])
    logger.warning("Refunded duplicate trial order %s (%s)", order.order_id, refund_id)
    return True


def hasattr_purchase(order: BillingOrder) -> bool:
    return TrialPurchase.objects.filter(billing_order=order).exists()


def refund_in_full(payment_id: str, amount_paise: int | None, *, notes: dict) -> str:
    """Refund ``amount_paise`` (None: the whole payment) of a captured payment and return the
    refund id. A payment that Razorpay shows as already refunded isn't refunded twice. Raises
    ``RazorpayError``."""
    client = razorpay.get_razorpay_client()
    payment = client.fetch_payment(payment_id)
    paid = payment.get("amount")
    refunded = payment.get("amount_refunded")
    refunded = refunded if isinstance(refunded, int) and not isinstance(refunded, bool) else 0
    if amount_paise is None:
        if not isinstance(paid, int) or isinstance(paid, bool):
            raise razorpay.RazorpayError("Razorpay returned a payment without an amount.")
        amount_paise = paid
    if refunded >= amount_paise:
        return "already_refunded"
    refund = client.refund_payment(payment_id, amount=amount_paise - refunded, notes=notes)
    refund_id = refund.get("id")
    if not isinstance(refund_id, str) or not refund_id:
        raise razorpay.RazorpayError("Razorpay did not return a refund id.")
    return refund_id


def unrefunded_duplicate_orders(*, older_than: timedelta = timedelta(minutes=10)):
    """Paid trial orders that started no trial and haven't been refunded yet."""
    return BillingOrder.objects.filter(
        kind=BillingOrder.Kind.TRIAL,
        status=OrderStatus.PAID,
        refund_id="",
        trial_purchase__isnull=True,
        updated_at__lte=timezone.now() - older_than,
        payment_id__startswith="pay_",
    )


# --- The first-month offer ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OfferQuote:
    """Integer paise; ``list``/``discount``/``subtotal`` before GST."""

    purchase: TrialPurchase
    discount_percent: int
    list_price_paise: int
    discount_paise: int
    subtotal_paise: int
    first_charge_paise: int
    first_period_end: datetime
    recurring_charge_paise: int


def purchase_for(workspace) -> TrialPurchase | None:
    return TrialPurchase.objects.filter(workspace=workspace).first()


def offer_open(purchase: TrialPurchase | None, now: datetime) -> bool:
    return purchase is not None and purchase.offer_used_at is None and now < purchase.offer_ends_at


def first_period_end(purchase: TrialPurchase, now: datetime) -> datetime:
    """The end of the discounted month: it starts when the trial ends (or now, after it) with
    ``addon``; with ``offer_id`` Razorpay starts it now."""
    start = max(now, purchase.trial_ends_at) if razorpay.offer_starts_later() else now
    # Whole seconds: Razorpay's start_at is a unix timestamp.
    return services.period_end_after(start, Subscription.Interval.MONTHLY).replace(microsecond=0)


def offer_quote(
    workspace,
    plan: Plan,
    interval: str,
    *,
    now: datetime | None = None,
    purchase: TrialPurchase | None = None,
    buyer_state_code: str | None = None,
    numbers_ok: bool | None = None,
) -> OfferQuote | None:
    """The discounted first month of ``plan`` for ``workspace``, or None when there is no offer
    (no trial bought, offer used or over, not monthly, no price, under Razorpay's minimum, or
    no Razorpay Offer configured for ``offer_id``)."""
    now = now or timezone.now()
    purchase = purchase if purchase is not None else purchase_for(workspace)
    if interval != Subscription.Interval.MONTHLY or not offer_open(purchase, now):
        return None
    if not razorpay.offer_available_for(plan.slug):
        return None
    if numbers_ok is None:
        numbers_ok = offer_numbers_ok(workspace, purchase)
    if not numbers_ok:
        return None
    try:
        snapshot = prices.razorpay_plan(plan, interval)
    except (prices.PlanPriceNotConfigured, razorpay.RazorpayError):
        return None
    list_price = prices.base_price_paise(snapshot.amount_paise)
    if buyer_state_code is None:
        profile = services.get_billing_profile(workspace)
        buyer_state_code = profile.state_code
    discount = promo_codes.discount_for(list_price, purchase.discount_percent)
    subtotal = list_price - discount
    first_charge = invoices.compute_gst(
        subtotal,
        buyer_state_code=buyer_state_code,
        seller_state_code=settings.BILLING_SELLER_STATE_CODE,
        rate_percent=prices.gst_rate_percent(),
    ).total_paise
    if first_charge < MIN_AMOUNT_PAISE:
        return None
    return OfferQuote(
        purchase=purchase,
        discount_percent=purchase.discount_percent,
        list_price_paise=list_price,
        discount_paise=discount,
        subtotal_paise=subtotal,
        first_charge_paise=first_charge,
        first_period_end=first_period_end(purchase, now),
        recurring_charge_paise=snapshot.amount_paise,
    )


def first_month_offer_data(quote: OfferQuote | None) -> dict | None:
    """``Plan.first_month_offer``."""
    if quote is None:
        return None
    return {
        "discount_percent": quote.discount_percent,
        "list_price_paise": quote.list_price_paise,
        "subtotal_paise": quote.subtotal_paise,
        "first_charge_paise": quote.first_charge_paise,
        "first_period_end": quote.first_period_end,
        "recurring_charge_paise": quote.recurring_charge_paise,
    }


def trial_offer(subscription: Subscription, *, now: datetime | None = None) -> dict:
    """``Subscription.trial_offer``."""
    now = now or timezone.now()
    workspace = subscription.workspace
    row = trial_settings()
    purchase = purchase_for(workspace)
    used = purchase is not None or used_by_business(workspace)
    if used:
        reason = "already_used"
    elif subscription.status != Status.AWAITING_PAYMENT:
        reason = "not_needed"
    elif not row.trial_on_sale:
        reason = "not_on_sale"
    else:
        reason = None
    trial = None
    if reason is None:
        profile = services.get_billing_profile(workspace)
        trial = {
            "price_paise": row.trial_price_paise,
            "amount_paise": trial_amount_paise(row.trial_price_paise, profile.state_code),
            "days": row.trial_days,
        }
    offer = None
    if offer_open(purchase, now) and offer_numbers_ok(workspace, purchase):
        offer = {
            "discount_percent": purchase.discount_percent,
            "ends_at": purchase.offer_ends_at,
            "first_period_end_if_bought_now": first_period_end(purchase, now),
        }
    return {
        "can_buy_trial": reason is None,
        "trial_unavailable_reason": reason,
        "trial": trial,
        "purchased": purchase is not None,
        "trial_ends_at": purchase.trial_ends_at if purchase else None,
        "offer": offer,
        "offer_used": bool(purchase and purchase.offer_used_at),
    }


# --- Emails ---------------------------------------------------------------------------------

# Days before the trial ends when "trial ending" goes out (largest first).
TRIAL_ENDING_DAYS = (3, 1)
OFFER_ENDING_DAYS = 2
FIRST_CHARGE_DAYS = 3


def days_left(moment: datetime, now: datetime) -> int:
    """Calendar days in India from ``now`` to ``moment``."""
    return (
        timezone.localtime(moment, invoices.INDIA_TZ).date()
        - timezone.localtime(now, invoices.INDIA_TZ).date()
    ).days


def _queue(kind: str, object_id, key: str, emails: list[str]) -> None:
    from .tasks import send_trial_email

    for email in emails:
        # A named function, not a partial: Django logs a failed robust hook by __qualname__.
        def queue_email(kind=kind, object_id=str(object_id), email=email, key=key):
            send_trial_email.delay(kind, object_id, email, key)

        transaction.on_commit(queue_email, robust=True)


def queue_trial_started_emails(purchase_pk) -> None:
    """After the trial order is fulfilled: the receipt email, once."""
    now = timezone.now()
    with transaction.atomic():
        claimed = TrialPurchase.objects.filter(
            pk=purchase_pk, started_email_sent_at__isnull=True
        ).update(started_email_sent_at=now, updated_at=now)
        if not claimed:
            return
        purchase = TrialPurchase.objects.select_related("workspace").get(pk=purchase_pk)
        if purchase.workspace_id is None:
            return
        subscription = services.get_subscription(purchase.workspace)
        _queue(
            "trial_started",
            purchase.pk,
            "started",
            services.renewal_reminder_recipients(subscription),
        )


def send_trial_emails(*, now: datetime | None = None) -> int:
    """Daily: "trial ending" (3 days and 1 day before, unless a plan is active), "offer ending"
    (2 days before, if unused and no plan is active) and "first charge upcoming" (3 days before
    an auto-pay plan's first full charge). Each is claimed on its row before it is queued, so it
    goes out once. Returns how many were claimed."""
    from .models import AutopayCheckout

    now = now or timezone.now()
    sent = 0
    ending = TrialPurchase.objects.filter(
        workspace__isnull=False,
        trial_ends_at__gt=now,
        trial_ends_at__lte=now + timedelta(days=max(TRIAL_ENDING_DAYS) + 1),
        workspace__billing_subscription__status=Status.TRIALING,
    )
    for purchase in ending:
        left = days_left(purchase.trial_ends_at, now)
        due = [days for days in TRIAL_ENDING_DAYS if left <= days]
        if not due:
            continue
        key = str(min(due))
        if purchase.trial_ending_key == key:
            continue
        with transaction.atomic():
            claimed = TrialPurchase.objects.filter(
                pk=purchase.pk, trial_ending_key=purchase.trial_ending_key
            ).update(trial_ending_key=key, updated_at=now)
            if claimed:
                subscription = services.get_subscription(purchase.workspace)
                _queue(
                    "trial_ending",
                    purchase.pk,
                    key,
                    services.renewal_reminder_recipients(subscription),
                )
                sent += 1

    offer_ending = TrialPurchase.objects.filter(
        workspace__isnull=False,
        offer_used_at__isnull=True,
        offer_ending_sent_at__isnull=True,
        offer_ends_at__gt=now,
        offer_ends_at__lte=now + timedelta(days=OFFER_ENDING_DAYS + 1),
    ).exclude(workspace__billing_subscription__status=Status.ACTIVE)
    for purchase in offer_ending:
        if days_left(purchase.offer_ends_at, now) > OFFER_ENDING_DAYS:
            continue
        with transaction.atomic():
            claimed = TrialPurchase.objects.filter(
                pk=purchase.pk, offer_ending_sent_at__isnull=True
            ).update(offer_ending_sent_at=now, updated_at=now)
            if claimed:
                subscription = services.get_subscription(purchase.workspace)
                _queue(
                    "offer_ending",
                    purchase.pk,
                    "offer",
                    services.renewal_reminder_recipients(subscription),
                )
                sent += 1

    checkouts = AutopayCheckout.objects.filter(
        status=AutopayCheckout.Status.AUTHENTICATED,
        first_charge_email_sent_at__isnull=True,
        workspace__billing_subscription__status=Status.ACTIVE,
        workspace__billing_subscription__cancel_at_period_end=False,
        workspace__billing_subscription__current_period_end__gt=now,
        workspace__billing_subscription__current_period_end__lte=now
        + timedelta(days=FIRST_CHARGE_DAYS + 1),
    ).select_related("workspace__billing_subscription")
    for checkout in checkouts:
        subscription = checkout.workspace.billing_subscription
        if subscription.razorpay_subscription_id != checkout.razorpay_subscription_id:
            continue
        if days_left(subscription.current_period_end, now) > FIRST_CHARGE_DAYS:
            continue
        with transaction.atomic():
            claimed = AutopayCheckout.objects.filter(
                pk=checkout.pk, first_charge_email_sent_at__isnull=True
            ).update(first_charge_email_sent_at=now, updated_at=now)
            if claimed:
                _queue(
                    "first_charge_upcoming",
                    checkout.pk,
                    "first_charge",
                    services.renewal_reminder_recipients(subscription),
                )
                sent += 1
    if sent:
        logger.info("Queued %d trial email(s)", sent)
    return sent


def new_subscription_defaults() -> dict:
    """Field values of a new workspace's subscription: ``awaiting_payment`` on the trial plan
    with no trial end. ``BILLING_NEW_SUBSCRIPTION_STATUS = "trialing"`` (test settings only)
    starts the old 14-day trial instead, which the other apps' tests rely on."""
    from .plans import TRIAL_DAYS

    status = getattr(settings, "BILLING_NEW_SUBSCRIPTION_STATUS", Status.AWAITING_PAYMENT)
    if status == Status.TRIALING:
        return {
            "status": Status.TRIALING,
            "trial_ends_at": lambda: timezone.now() + timedelta(days=TRIAL_DAYS),
        }
    return {"status": Status.AWAITING_PAYMENT, "trial_ends_at": None}


def _link(workspace_id, page: str = "billing/plans") -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/app/w/{workspace_id}/{page}"


def _on(moment: datetime) -> str:
    return f"{timezone.localtime(moment, invoices.INDIA_TZ):%d %b %Y}"


def _offer_rows(workspace, purchase: TrialPurchase, now: datetime) -> list[dict]:
    """The first-month price of every plan on sale, from Razorpay's prices."""
    rows = []
    plans = prices.prefetch(Plan.objects.filter(is_active=True).order_by("sort_order", "slug"))
    for plan in plans:
        quote = offer_quote(
            workspace, plan, Subscription.Interval.MONTHLY, now=now, purchase=purchase
        )
        if quote is None:
            continue
        rows.append(
            {
                "plan": plan.name,
                "first_month": invoices.format_inr(quote.first_charge_paise),
                "monthly": invoices.format_inr(quote.recurring_charge_paise),
            }
        )
    return rows


def email_context(kind: str, object_id: str, key: str, *, now: datetime) -> dict | None:
    """The template context of one paid-trial email, or None when it no longer applies."""
    from .models import AutopayCheckout

    if kind == "first_charge_upcoming":
        checkout = (
            AutopayCheckout.objects.select_related("plan", "workspace").filter(pk=object_id).first()
        )
        if checkout is None:
            return None
        subscription = services.get_subscription(checkout.workspace)
        if (
            subscription.status != Status.ACTIVE
            or subscription.cancel_at_period_end
            or subscription.razorpay_subscription_id != checkout.razorpay_subscription_id
            or subscription.current_period_end is None
            or subscription.current_period_end <= now
        ):
            return None
        return {
            "workspace": checkout.workspace.name,
            "plan": checkout.plan.name,
            "charge_on": _on(subscription.current_period_end),
            "amount": invoices.format_inr(checkout.recurring_charge_paise),
            "interval": "year" if checkout.interval == Subscription.Interval.ANNUAL else "month",
            "offer_month": checkout.is_offer,
            "link": _link(checkout.workspace_id, "billing"),
        }

    purchase = TrialPurchase.objects.select_related("workspace").filter(pk=object_id).first()
    if purchase is None or purchase.workspace is None:
        return None
    workspace = purchase.workspace
    subscription = services.get_subscription(workspace)
    context = {
        "workspace": workspace.name,
        "plan": trial_plan().name,
        "days": purchase.trial_days,
        "trial_ends_on": _on(purchase.trial_ends_at),
        "discount_percent": purchase.discount_percent,
        "offer_ends_on": _on(purchase.offer_ends_at),
        "link": _link(workspace.pk),
    }
    if kind == "trial_started":
        context["amount_paid"] = invoices.format_inr(purchase.amount_paise)
        return context
    if kind == "trial_ending":
        if subscription.status != Status.TRIALING or purchase.trial_ending_key != key:
            return None
        context["ends_tomorrow"] = key == "1"
        context["first_month_after_trial"] = razorpay.offer_starts_later()
    elif kind == "offer_ending":
        if subscription.status == Status.ACTIVE or not offer_open(purchase, now):
            return None
    else:
        return None
    rows = _offer_rows(workspace, purchase, now)
    if not offer_open(purchase, now):
        rows = []
    context["offers"] = rows
    return context
