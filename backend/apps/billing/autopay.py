"""Auto-pay plan checkouts (docs/contracts/billing-paid-trial.md): each creates a Razorpay
subscription and an :class:`AutopayCheckout` with what the customer saw.

Three kinds:

- **full price**: the plan starts when Razorpay reports the mandate approved; Razorpay charges
  the plan amount itself (the existing flow, ``services.activate``).
- **first-month offer** (a workspace that bought the trial): the discounted month is paid when
  the mandate is approved, then the plan amount from the end of that month. Granted only when
  Razorpay says ``authenticated``/``active`` *and* the first payment (found by
  :func:`apps.billing.razorpay.first_paid_invoice`) is captured for exactly the snapshot amount.
- **plan change** (``starts_at``): while a plan is paid until a date (auto-pay cancelled at
  period end, or prepaid), a new subscription starts then. Razorpay's update API is never used
  (it refuses UPI mandates). Once approved it waits; at ``starts_at`` it becomes the workspace's
  subscription (:func:`take_over`, from the hourly task or the new subscription's first
  ``activated``/``charged`` webhook).

Locks: auto-pay checkout -> subscription -> trial purchase. Network calls happen before the
locks are taken.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import entitlements, invoices, prices, razorpay, services, transitions, trial
from .models import (
    AutopayCheckout,
    BillingProvider,
    PaymentMode,
    Plan,
    StrayPayment,
    Subscription,
    TrialPurchase,
)

logger = logging.getLogger(__name__)

Status = Subscription.Status
Interval = Subscription.Interval
CheckoutStatus = AutopayCheckout.Status
Mechanism = AutopayCheckout.Mechanism

RECONCILE_AFTER = timedelta(minutes=30)
# An open checkout is handed out again only this long; an older one is replaced (and cancelled).
REUSE_FOR = timedelta(minutes=20)
# A captured payment whose mandate isn't approved is refunded only after this long (UPI mandate
# registration can lag the capture), unless Razorpay has ended the subscription.
REFUND_UNAPPROVED_AFTER = timedelta(minutes=60)
ABANDON_AFTER = timedelta(hours=24)
ENDED_RAZORPAY_STATUSES = frozenset({"cancelled", "completed", "expired"})
# ``AutopayCheckout.problem`` prefixes: a refund is due, or the first payment didn't match.
# A Razorpay subscription that won't charge (any more) past its period end.
NOT_CHARGING_STATUSES = frozenset({"halted", "pending", "paused"})
OVERDUE_AFTER = timedelta(hours=2)
CHARGE_CLOCK_SKEW = timedelta(minutes=10)
REFUND_PREFIX = "Refund:"
MISMATCH_PREFIX = "Mismatch:"
NUMBER_USED_PROBLEM = (
    "Needs attention: a WhatsApp number of another business's trial was connected before this "
    "discounted month was paid. Honoured; check the business."
)
MANDATE_CHECK_NOTE = "Razorpay may place a small refundable check to approve the mandate."


def _date(moment: datetime) -> str:
    return f"{timezone.localtime(moment, invoices.INDIA_TZ):%d %b %Y}"


def _period_word(interval: str) -> str:
    return "year" if interval == Interval.ANNUAL else "month"


def change_not_allowed_message(period_end: datetime) -> str:
    return (
        "To change your plan, first cancel your current plan in Billing. You keep it until "
        f"{_date(period_end)}, then your new plan starts with no gap."
    )


def change_start(subscription: Subscription, now: datetime) -> datetime | None:
    """When a new auto-pay plan must start: None for now, else the end of the paid period of
    an active plan that won't renew (auto-pay cancelled at period end, or prepaid). Raises
    ``SubscriptionAlreadyActive`` while an auto-pay plan still renews."""
    if subscription.status != Status.ACTIVE:
        return None
    period_end = subscription.current_period_end
    if period_end is None or period_end <= now:
        raise services.SubscriptionAlreadyActive()
    if subscription.is_prepaid or subscription.cancel_at_period_end:
        # Whole seconds: Razorpay's start_at is a unix timestamp.
        return period_end.replace(microsecond=0)
    raise services.SubscriptionAlreadyActive(change_not_allowed_message(period_end))


# --- Checkout -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Draft:
    """What a new checkout would be."""

    plan: Plan
    interval: str
    razorpay_plan_id: str
    list_price_paise: int
    recurring_charge_paise: int
    offer: "trial.OfferQuote | None"
    starts_at: datetime | None

    def matches(self, checkout: AutopayCheckout) -> bool:
        offer = self.offer
        return (
            checkout.plan_id == self.plan.pk
            and checkout.interval == self.interval
            and checkout.recurring_charge_paise == self.recurring_charge_paise
            and checkout.discount_percent == (offer.discount_percent if offer else None)
            and checkout.first_charge_paise == (offer.first_charge_paise if offer else 0)
            and checkout.starts_at == self.starts_at
            and (offer is None or checkout.mechanism == razorpay.offer_mechanism())
        )


def terms(checkout: AutopayCheckout, *, now: datetime) -> dict:
    """``CheckoutSession.terms``: what is charged today and next."""
    period = _period_word(checkout.interval)
    if checkout.is_scheduled:
        amount_today, next_at = 0, checkout.starts_at
    elif checkout.is_offer:
        amount_today, next_at = checkout.first_charge_paise, checkout.first_period_end
    else:
        amount_today = checkout.recurring_charge_paise
        next_at = services.period_end_after(now, checkout.interval)
    return {
        "amount_today_paise": amount_today,
        "next_charge_at": next_at,
        "next_charge_paise": checkout.recurring_charge_paise,
        "interval": checkout.interval,
        "discount_percent": checkout.discount_percent,
        "cancel_hint": (
            f"Cancel any time in Billing; you keep access until the end of the paid {period} "
            "and won't be charged again."
        ),
        "note": MANDATE_CHECK_NOTE if checkout.is_scheduled else None,
    }


def description(checkout: AutopayCheckout) -> str:
    plan = checkout.plan
    period = _period_word(checkout.interval)
    recurring = invoices.format_inr(checkout.recurring_charge_paise)
    if checkout.is_scheduled:
        return (
            f"{plan.name} plan from {_date(checkout.starts_at)}: {recurring} per {period} by "
            "auto-pay. Nothing is charged before then."
        )
    if checkout.is_offer:
        return (
            f"{plan.name} plan: {invoices.format_inr(checkout.first_charge_paise)} today for your "
            f"first month ({checkout.discount_percent}% off), then {recurring} a month by "
            f"auto-pay from {_date(checkout.first_period_end)}"
        )
    return services._checkout_description(plan, checkout.interval)


def _reusable(client, workspace, subscription: Subscription, draft: Draft):
    """The open checkout with the same snapshot while Razorpay still says ``created``."""
    for checkout in AutopayCheckout.objects.filter(
        workspace=workspace,
        status=CheckoutStatus.CREATED,
        plan=draft.plan,
        interval=draft.interval,
        created_at__gte=timezone.now() - REUSE_FOR,
        problem="",
    ).order_by("-created_at")[:3]:
        if not draft.matches(checkout):
            continue
        if not checkout.is_scheduled and subscription.razorpay_subscription_id not in (
            checkout.razorpay_subscription_id,
            checkout.replaces_razorpay_subscription_id or None,
        ):
            continue
        entity = client.fetch_subscription(checkout.razorpay_subscription_id)
        if entity.get("status") == "created":
            return checkout
    return None


def _notes(workspace, plan: Plan, interval: str, extra: dict) -> dict:
    return {"workspace_id": str(workspace.pk), "plan": plan.slug, "interval": interval, **extra}


def start_autopay_checkout(*, workspace, plan: Plan, interval: str) -> dict:
    """``POST subscription/checkout/`` on Razorpay: a full-price, offer or plan-change
    subscription (see the module docstring). Returns the ``CheckoutSession``."""
    profile = services.get_billing_profile(workspace)
    if not profile.is_complete:
        raise services.BillingProfileRequired()
    now = timezone.now()
    subscription = services.get_subscription(workspace)
    starts_at = change_start(subscription, now)
    snapshot = services.require_razorpay_plan(plan, interval)
    offer = None
    if starts_at is None:
        offer = trial.offer_quote(
            workspace, plan, interval, now=now, buyer_state_code=profile.state_code
        )
    draft = Draft(
        plan=plan,
        interval=interval,
        razorpay_plan_id=snapshot.pk,
        list_price_paise=prices.base_price_paise(snapshot.amount_paise),
        recurring_charge_paise=snapshot.amount_paise,
        offer=offer,
        starts_at=starts_at,
    )

    created = None
    try:
        client = razorpay.get_razorpay_client()
        checkout = _reusable(client, workspace, subscription, draft)
        if checkout is None:
            created = _create_at_razorpay(client, workspace, draft)
    except razorpay.OfferMismatch as exc:
        logger.error("Offer checkout refused for workspace %s: %s", workspace.pk, exc)
        raise services.BillingUnavailable() from exc
    except razorpay.RazorpayError as exc:
        logger.error("Razorpay checkout failed for workspace %s: %s", workspace.pk, exc)
        raise services.BillingUnavailable() from exc

    superseded: list[str] = []
    with transaction.atomic():
        # Locks: checkout rows, then the subscription, then the trial purchase (as everywhere).
        older_changes = []
        if draft.starts_at is not None:
            older_changes = [
                change
                for change in _scheduled_siblings(
                    workspace.pk,
                    statuses=(CheckoutStatus.CREATED, CheckoutStatus.AUTHENTICATED),
                )
                if change.status == CheckoutStatus.CREATED
            ]
        # Other open tabs that replace a plan retrying a charge (dropped below when that plan
        # is still retrying), locked before the subscription like every checkout row.
        # A tab with a refund due or an amount mismatch (``problem``) stays for reconcile and
        # the owner.
        older_tabs = []
        if draft.starts_at is None:
            older_tabs = list(
                AutopayCheckout.objects.select_for_update(of=("self",))
                .filter(
                    workspace=workspace,
                    status=CheckoutStatus.CREATED,
                    starts_at__isnull=True,
                    problem="",
                )
                .exclude(replaces_razorpay_subscription_id="")
                .order_by("pk")
            )
        subscription = services.get_subscription(workspace, for_update=True)
        try:
            change_start(subscription, now)
        except services.SubscriptionAlreadyActive:
            if created is not None:
                transaction.on_commit(partial(services._cancel_quietly, created["id"]))
            raise
        if created is not None:
            checkout = AutopayCheckout.objects.create(workspace=workspace, **created["fields"])
        if offer is not None:
            purchase = TrialPurchase.objects.select_for_update().get(pk=offer.purchase.pk)
            trial.remember_numbers(purchase, workspace)
        razorpay_id = checkout.razorpay_subscription_id
        if checkout.is_scheduled:
            # Only one plan change waits at a time: older unapproved ones are dropped.
            for older in older_changes:
                if older.pk == checkout.pk:
                    continue
                older.status = CheckoutStatus.ABANDONED
                older.save(update_fields=["status", "updated_at"])
                superseded.append(older.razorpay_subscription_id)
        elif transitions.keeps_live_subscription(subscription):
            # A plan retrying a failed charge stays until this checkout is paid (``_apply``
            # cancels it then); earlier tabs replacing it are dropped: abandoned (so a late
            # payment on one is refunded as a stray payment, never granted on a mandate we
            # cancel here) and cancelled at Razorpay (retried by ``reconcile``).
            live_id = subscription.razorpay_subscription_id
            if checkout.replaces_razorpay_subscription_id != live_id:
                checkout.replaces_razorpay_subscription_id = live_id
                checkout.save(update_fields=["replaces_razorpay_subscription_id", "updated_at"])
            for older in older_tabs:
                if older.pk == checkout.pk or older.replaces_razorpay_subscription_id != live_id:
                    continue
                older.status = CheckoutStatus.ABANDONED
                older.save(update_fields=["status", "updated_at"])
                superseded.append(older.razorpay_subscription_id)
        else:
            replaced = transitions.start_checkout(
                subscription, razorpay_subscription_id=razorpay_id, plan=plan, interval=interval
            )
            if replaced:
                superseded.append(replaced)
                if not checkout.replaces_razorpay_subscription_id:
                    checkout.replaces_razorpay_subscription_id = replaced
                    checkout.save(update_fields=["replaces_razorpay_subscription_id", "updated_at"])
            subscription.save()
    for old_id in superseded:
        services._cancel_quietly(old_id)
    if not checkout.is_scheduled:
        # A new plan now: a plan change approved earlier can't also start later.
        cancel_pending_changes(workspace)
    entitlements.clear_cache(workspace)
    session = services._checkout_session(
        BillingProvider.RAZORPAY,
        payment_mode=PaymentMode.AUTOPAY,
        plan=plan,
        interval=interval,
        profile=profile,
        description=description(checkout),
    )
    session.update(
        key_id=settings.RAZORPAY_KEY_ID,
        subscription_id=checkout.razorpay_subscription_id,
        terms=terms(checkout, now=now),
    )
    return session


def _create_at_razorpay(client, workspace, draft: Draft) -> dict:
    total_count = razorpay.TOTAL_COUNT[draft.interval]
    offer = draft.offer
    fields: dict[str, Any] = {
        "plan": draft.plan,
        "interval": draft.interval,
        "list_price_paise": draft.list_price_paise,
        "recurring_charge_paise": draft.recurring_charge_paise,
        "starts_at": draft.starts_at,
    }
    if offer is not None:
        result = razorpay.create_first_month_offer_subscription(
            plan_id=draft.razorpay_plan_id,
            plan_slug=draft.plan.slug,
            total_count=total_count,
            notes=_notes(workspace, draft.plan, draft.interval, {"offer": "first_month"}),
            list_price_paise=offer.list_price_paise,
            discount_percent=offer.discount_percent,
            first_charge_paise=offer.first_charge_paise,
            first_period_end=offer.first_period_end,
            recurring_charge_paise=offer.recurring_charge_paise,
        )
        entity = result.entity
        fields.update(
            discount_percent=offer.discount_percent,
            first_charge_paise=result.first_charge_paise,
            first_period_end=offer.first_period_end,
            mechanism=result.mechanism,
            razorpay_offer_id=result.razorpay_offer_id,
            trial_purchase=offer.purchase,
        )
    elif draft.starts_at is not None:
        entity = client.create_subscription(
            plan_id=draft.razorpay_plan_id,
            total_count=total_count,
            notes=_notes(workspace, draft.plan, draft.interval, {"change": "1"}),
            start_at=int(draft.starts_at.timestamp()),
        )
        fields["replaces_razorpay_subscription_id"] = (
            services.get_subscription(workspace).razorpay_subscription_id or ""
        )
    else:
        entity = client.create_subscription(
            plan_id=draft.razorpay_plan_id,
            total_count=total_count,
            notes=_notes(workspace, draft.plan, draft.interval, {}),
        )
    subscription_id = entity.get("id")
    if not isinstance(subscription_id, str) or not subscription_id or len(subscription_id) > 64:
        raise razorpay.RazorpayError("Razorpay did not return a subscription id.")
    fields["razorpay_subscription_id"] = subscription_id
    return {"id": subscription_id, "fields": fields}


# --- Confirmation ---------------------------------------------------------------------------


def first_payment(
    checkout: AutopayCheckout, charged_payment: dict | None = None
) -> razorpay.FirstPayment | None:
    """The checkout's first captured payment: the ``subscription.charged`` payment when given
    (an ``offer_id`` offer or a full-price plan is charged at approval; the ``addon`` offer's
    charge events come only later, at ``start_at``), otherwise the subscription's first paid
    invoice. Raises ``RazorpayError`` when Razorpay can't be reached."""
    if (
        checkout.mechanism != Mechanism.ADDON
        and charged_payment
        and charged_payment.get("status") == "captured"
    ):
        amount = charged_payment.get("amount")
        payment_id = charged_payment.get("id")
        if isinstance(payment_id, str) and isinstance(amount, int) and not isinstance(amount, bool):
            return razorpay.FirstPayment(
                payment_id[:64], amount, str(charged_payment.get("invoice_id") or "")[:64]
            )
    return razorpay.first_paid_invoice(checkout.razorpay_subscription_id)


def confirm(
    checkout: AutopayCheckout,
    entity: dict,
    *,
    charged_payment: dict | None = None,
    now: datetime | None = None,
) -> str:
    """Grant what ``checkout`` sold, once, if Razorpay says the mandate is approved (and, for
    an offer, its first payment is captured for the snapshot amount). Idempotent.

    Returns ``confirmed``, ``duplicate``, ``waiting`` (not approved or not paid yet),
    ``mismatch`` (paid another amount: not granted, left for the owner), ``refunding`` (paid
    but not valid any more), ``superseded`` (not the workspace's checkout any more) or
    ``ignored`` (abandoned or refunded already)."""
    if checkout.status != CheckoutStatus.CREATED:
        return "duplicate" if checkout.status == CheckoutStatus.AUTHENTICATED else "ignored"
    if entity.get("status") not in services.RAZORPAY_ACTIVE_STATUSES:
        return "waiting"
    payment = None
    if not checkout.is_scheduled:
        # Approving the mandate isn't paying: a captured first payment is required (the offer
        # month, or the first cycle of a full-price plan). A plan change is charged later, at
        # its start (``take_over``).
        payment = first_payment(checkout, charged_payment)
        if payment is None:
            logger.info(
                "Checkout %s is approved but its first payment isn't captured yet",
                checkout.razorpay_subscription_id,
            )
            return "waiting"
    with transaction.atomic():
        outcome = _apply(checkout.pk, entity, payment, now or timezone.now())
    entitlements.clear_cache(checkout.workspace)
    return outcome


def _scheduled_siblings(workspace_id, *, statuses) -> list[AutopayCheckout]:
    """The workspace's plan changes that haven't started, locked in primary-key order (every
    caller locks checkout rows in this order, before the subscription)."""
    return list(
        AutopayCheckout.objects.select_for_update(of=("self",))
        .filter(
            workspace_id=workspace_id,
            starts_at__isnull=False,
            applied_at__isnull=True,
            status__in=statuses,
        )
        .order_by("pk")
    )


def _apply(checkout_pk, entity: dict, payment, now: datetime) -> str:
    # Lock order everywhere: checkout rows (siblings by pk), then the subscription, then the
    # trial purchase.
    target = AutopayCheckout.objects.values("workspace_id", "starts_at").get(pk=checkout_pk)
    siblings = []
    if target["starts_at"] is not None:
        siblings = _scheduled_siblings(
            target["workspace_id"],
            statuses=(CheckoutStatus.CREATED, CheckoutStatus.AUTHENTICATED),
        )
    checkout = (
        AutopayCheckout.objects.select_for_update(of=("self",))
        .select_related("plan", "workspace")
        .get(pk=checkout_pk)
    )
    if checkout.status != CheckoutStatus.CREATED:
        return "duplicate" if checkout.status == CheckoutStatus.AUTHENTICATED else "ignored"
    # A decision taken under this lock earlier (reconcile chose a refund, or the amount didn't
    # match) is final: never granted afterwards.
    if checkout.problem.startswith(REFUND_PREFIX):
        return "refunding"
    if is_mismatched(checkout):
        return "mismatch"
    subscription = services.get_subscription(checkout.workspace, for_update=True)
    purchase = None
    if checkout.trial_purchase_id:
        purchase = TrialPurchase.objects.select_for_update().get(pk=checkout.trial_purchase_id)

    if checkout.is_scheduled:
        checkout.status = CheckoutStatus.AUTHENTICATED
        checkout.authenticated_at = now
        checkout.save(update_fields=["status", "authenticated_at", "updated_at"])
        # The newest approved plan change wins; an earlier one is cancelled at Razorpay.
        for older in siblings:
            if older.pk == checkout.pk or older.status != CheckoutStatus.AUTHENTICATED:
                continue
            older.status = CheckoutStatus.ABANDONED
            older.save(update_fields=["status", "updated_at"])
            refund_kept_charge(older, "dropped_change")
            transaction.on_commit(partial(services._cancel_quietly, older.razorpay_subscription_id))
        logger.info(
            "Plan change %s of workspace %s approved; it starts %s",
            checkout.razorpay_subscription_id,
            checkout.workspace_id,
            checkout.starts_at.isoformat(),
        )
        return "confirmed"

    replacing_live = bool(checkout.replaces_razorpay_subscription_id) and (
        subscription.razorpay_subscription_id == checkout.replaces_razorpay_subscription_id
        and transitions.keeps_live_subscription(subscription)
    )
    if subscription.razorpay_subscription_id != checkout.razorpay_subscription_id and not (
        replacing_live
    ):
        logger.warning(
            "Checkout %s of workspace %s was approved after another checkout replaced it",
            checkout.razorpay_subscription_id,
            checkout.workspace_id,
        )
        if payment is not None:
            _mark_for_refund(checkout, payment.payment_id, "superseded")
        return "superseded"

    if checkout.is_offer:
        if payment.amount_paise != checkout.first_charge_paise:
            checkout.problem = (
                f"{MISMATCH_PREFIX} first payment {payment.payment_id} was "
                f"{payment.amount_paise} paise; {checkout.first_charge_paise} expected. Not "
                "granted; the mandate was cancelled. Refund it in Razorpay if appropriate."
            )[:255]
            checkout.first_payment_id = checkout.first_payment_id or payment.payment_id
            checkout.save(update_fields=["problem", "first_payment_id", "updated_at"])
            logger.error(
                "Offer checkout %s: %s", checkout.razorpay_subscription_id, checkout.problem
            )
            # Never let the full plan amount be charged later on a mandate we didn't honour.
            transaction.on_commit(partial(cancel_at_razorpay, checkout.razorpay_subscription_id))
            return "mismatch"
        if purchase is not None and purchase.offer_used_at is not None:
            logger.warning(
                "Offer checkout %s paid after the workspace's offer was used; refunding",
                checkout.razorpay_subscription_id,
            )
            _mark_for_refund(checkout, payment.payment_id, "offer_already_used")
            if subscription.checkout_in_progress:
                services.abandon_checkout(subscription, keep_trial=True, now=now)
                subscription.save()
            return "refunding"
        if purchase is not None and now >= purchase.offer_ends_at:
            logger.info(
                "Offer checkout %s approved after the offer ended; honoured (the customer "
                "saw and paid that price)",
                checkout.razorpay_subscription_id,
            )
        if purchase is not None and not trial.offer_numbers_ok(checkout.workspace, purchase):
            # Connected after the offer checkout was created: the customer saw and paid that
            # price, so it is honoured, and flagged for the owner.
            checkout.problem = NUMBER_USED_PROBLEM
            logger.warning(
                "Offer checkout %s paid with a WhatsApp number of another business's trial; "
                "honoured and flagged",
                checkout.razorpay_subscription_id,
            )
        _grant_offer(checkout, subscription, purchase, payment, entity, now)
    else:
        if payment.amount_paise != checkout.recurring_charge_paise:
            checkout.problem = (
                f"{MISMATCH_PREFIX} first payment {payment.payment_id} was "
                f"{payment.amount_paise} paise; {checkout.recurring_charge_paise} expected. Not "
                "granted; the mandate was cancelled. Refund it in Razorpay if appropriate."
            )[:255]
            checkout.first_payment_id = checkout.first_payment_id or payment.payment_id
            checkout.save(update_fields=["problem", "first_payment_id", "updated_at"])
            logger.error("Checkout %s: %s", checkout.razorpay_subscription_id, checkout.problem)
            transaction.on_commit(partial(cancel_at_razorpay, checkout.razorpay_subscription_id))
            return "mismatch"
        # The period this payment bought: Razorpay's when its entity has one that is still
        # running, else one interval from now; never the previous subscription's dates.
        period_start = services.timestamp_to_datetime(entity.get("current_start")) or now
        period_end = services.timestamp_to_datetime(entity.get("current_end"))
        if period_end is None or period_end <= now:
            period_start, period_end = now, services.period_end_after(now, checkout.interval)
        customer_id = entity.get("customer_id")
        transitions.grant_paid_period(
            subscription,
            now=now,
            plan=checkout.plan,
            interval=checkout.interval,
            period_start=period_start,
            period_end=period_end,
            customer_id=customer_id if isinstance(customer_id, str) else None,
            cancel_at_period_end=False,
            razorpay_subscription_id=checkout.razorpay_subscription_id,
        )
        subscription.save()
        services.create_paid_invoice(
            subscription=subscription,
            payment_id=payment.payment_id,
            issued_at=now,
            period_start=period_start,
            period_end=period_end,
            razorpay_invoice_id=payment.invoice_id,
            amount_paid_paise=payment.amount_paise,
        )
        checkout.first_payment_id = payment.payment_id
    checkout.status = CheckoutStatus.AUTHENTICATED
    checkout.authenticated_at = now
    checkout.save()
    if replacing_live:
        # The retrying subscription it replaces is cancelled now that this one is paid.
        transaction.on_commit(partial(cancel_replaced, checkout.pk))
    logger.info(
        "Auto-pay checkout %s of workspace %s confirmed",
        checkout.razorpay_subscription_id,
        checkout.workspace_id,
    )
    return "confirmed"


def _grant_offer(checkout, subscription, purchase, payment, entity: dict, now: datetime) -> None:
    period_end = checkout.first_period_end
    if checkout.mechanism == Mechanism.OFFER_ID:
        period_end = services.timestamp_to_datetime(entity.get("current_end")) or period_end
    customer_id = entity.get("customer_id")
    transitions.grant_paid_period(
        subscription,
        now=now,
        plan=checkout.plan,
        interval=checkout.interval,
        period_start=now,
        period_end=period_end,
        customer_id=customer_id if isinstance(customer_id, str) else None,
        cancel_at_period_end=False,
        razorpay_subscription_id=checkout.razorpay_subscription_id,
    )
    subscription.save()
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment.payment_id,
        issued_at=now,
        period_start=now,
        period_end=period_end,
        razorpay_invoice_id=payment.invoice_id,
        amount_paid_paise=payment.amount_paise,
        description=f"{checkout.plan.name} plan, first month at {checkout.discount_percent}% off",
        offer_amounts=(checkout.list_price_paise, checkout.discount_paise),
    )
    checkout.first_payment_id = payment.payment_id
    if purchase is not None:
        purchase.offer_used_at = now
        purchase.offer_checkout = checkout
        purchase.save(update_fields=["offer_used_at", "offer_checkout", "updated_at"])
        trial.remember_numbers(purchase, checkout.workspace)


def _mark_for_refund(checkout: AutopayCheckout, payment_id: str, reason: str) -> None:
    checkout.first_payment_id = checkout.first_payment_id or payment_id
    checkout.problem = f"{REFUND_PREFIX} {reason}"[:255]
    checkout.save(update_fields=["first_payment_id", "problem", "updated_at"])
    transaction.on_commit(partial(_queue_refund, checkout.pk, reason))


def _queue_refund(checkout_pk, reason: str) -> None:
    from .tasks import refund_autopay_checkout

    try:
        refund_autopay_checkout.delay(str(checkout_pk), reason)
    except Exception:  # the reconcile task tries again
        logger.exception("Could not queue the refund of auto-pay checkout %s", checkout_pk)


def refund_checkout(checkout_pk, reason: str) -> bool:
    """Cancel the checkout's Razorpay subscription, then refund its captured first payment in
    full, once. The cancel doesn't wait for the refund: if it fails it is retried by
    ``reconcile`` (``razorpay_cancelled_at``). Raises ``RazorpayError`` from the refund (the
    caller retries)."""
    with transaction.atomic():
        # The row lock is held across the Razorpay calls on purpose: the decision (not
        # granted, refund due), the cancel and the refund happen once, and ``_apply`` waiting
        # on this lock then sees the outcome.
        checkout = AutopayCheckout.objects.select_for_update().filter(pk=checkout_pk).first()
        if (
            checkout is None
            or checkout.refund_id
            or not checkout.first_payment_id
            or checkout.status in (CheckoutStatus.AUTHENTICATED, CheckoutStatus.REFUNDED)
        ):
            return False
        if checkout.razorpay_cancelled_at is None:
            cancel_at_razorpay(checkout.razorpay_subscription_id)  # failures retried by reconcile
        refund_id = trial.refund_in_full(
            checkout.first_payment_id,
            None,
            notes={"reason": reason, "subscription_id": checkout.razorpay_subscription_id},
        )
        checkout.refund_id = refund_id[:64]
        checkout.status = CheckoutStatus.REFUNDED
        checkout.save(update_fields=["refund_id", "status", "updated_at"])
        subscription = services.get_subscription(checkout.workspace, for_update=True)
        if subscription.razorpay_subscription_id == checkout.razorpay_subscription_id and (
            subscription.checkout_in_progress
        ):
            services.abandon_checkout(subscription, keep_trial=True, now=timezone.now())
            subscription.save()
    logger.warning(
        "Refunded payment %s of auto-pay checkout %s (%s)",
        checkout.first_payment_id,
        checkout.razorpay_subscription_id,
        reason,
    )
    entitlements.clear_cache(checkout.workspace)
    return True


# --- Plan changes ---------------------------------------------------------------------------


def pending_change(workspace) -> AutopayCheckout | None:
    """The approved plan change waiting for the current period to end."""
    return (
        AutopayCheckout.objects.filter(
            workspace=workspace,
            status=CheckoutStatus.AUTHENTICATED,
            starts_at__isnull=False,
            applied_at__isnull=True,
        )
        .order_by("-authenticated_at")
        .first()
    )


def keep_early_charge(checkout_pk, payment: dict) -> str | None:
    """A captured first charge of an approved plan change that came before its start (more
    than the clock skew early): its payment id is kept on the change (``first_payment_id``), so
    ``take_over`` invoices it at the start and a change dropped before then refunds it
    (:func:`refund_kept_charge`). Returns ``logged``; ``refunding`` for a second, different
    early charge (refunded); None when the change isn't waiting any more (the caller goes on,
    so a dropped change's charge is refunded as a stray payment)."""
    payment_id = str(payment.get("id") or "")[:64]
    amount = payment.get("amount")
    with transaction.atomic():
        locked = AutopayCheckout.objects.select_for_update(of=("self",)).filter(pk=checkout_pk)
        checkout = locked.first()
        if (
            checkout is None
            or not checkout.is_scheduled
            or checkout.status != CheckoutStatus.AUTHENTICATED
            or checkout.applied_at is not None
        ):
            return None
        if checkout.first_payment_id == payment_id:
            return "logged"
        if checkout.first_payment_id:
            logger.error(
                "Second early charge %s on plan change %s (first %s): refunding",
                payment_id,
                checkout.razorpay_subscription_id,
                checkout.first_payment_id,
            )
            record_stray_payment(
                payment_id,
                razorpay_subscription_id=checkout.razorpay_subscription_id,
                workspace_id=checkout.workspace_id,
                reason="duplicate_change_charge",
            )
            return "refunding"
        if isinstance(amount, bool) or amount != checkout.recurring_charge_paise:
            logger.error(
                "Early charge %s on plan change %s was %r paise, %s expected: left for the owner",
                payment_id,
                checkout.razorpay_subscription_id,
                amount,
                checkout.recurring_charge_paise,
            )
            return "logged"
        checkout.first_payment_id = payment_id
        checkout.save(update_fields=["first_payment_id", "updated_at"])
    logger.info(
        "First charge %s of plan change %s captured before its start %s; applied then",
        payment_id,
        checkout.razorpay_subscription_id,
        checkout.starts_at.isoformat(),
    )
    return "logged"


def refund_kept_charge(checkout: AutopayCheckout, reason: str) -> None:
    """A plan change dropped before its start whose early first charge was kept: refunded in
    full as a stray payment (once per payment id), unless it was invoiced. Call it with the
    change's current row, in the transaction that drops it."""
    from .models import Invoice

    payment_id = checkout.first_payment_id
    if not checkout.is_scheduled or not payment_id or checkout.applied_at is not None:
        return
    if Invoice.objects.filter(payment_id=payment_id).exists():
        return
    logger.error(
        "Plan change %s of workspace %s dropped after its early charge %s: refunding",
        checkout.razorpay_subscription_id,
        checkout.workspace_id,
        payment_id,
    )
    record_stray_payment(
        payment_id,
        razorpay_subscription_id=checkout.razorpay_subscription_id,
        workspace_id=checkout.workspace_id,
        reason=reason,
    )


def _kept_charge(checkout: AutopayCheckout):
    """The early first charge kept on a plan change (:func:`keep_early_charge`) and not yet
    invoiced, in :func:`change_first_charge`'s shape; else None."""
    from .models import Invoice

    payment_id = checkout.first_payment_id
    if not payment_id or Invoice.objects.filter(payment_id=payment_id).exists():
        return None
    return (payment_id, checkout.recurring_charge_paise, "", None, None)


def change_first_charge(checkout: AutopayCheckout):
    """The captured first charge of an approved plan change, as Razorpay shows it, if we haven't
    invoiced it: ``(payment_id, amount, invoice_id, paid_at, billing_end)``, else None. The
    change's subscription has no cycle before its start, so its earliest paid invoice of exactly
    the snapshot amount is that charge, however early Razorpay took it. Raises
    ``RazorpayError`` when Razorpay can't be reached."""
    from .models import Invoice

    client = razorpay.get_razorpay_client()
    paid = [
        invoice
        for invoice in client.fetch_subscription_invoices(checkout.razorpay_subscription_id)
        if invoice.get("status") == "paid"
        and invoice.get("payment_id")
        and invoice.get("amount_paid") == checkout.recurring_charge_paise
    ]
    if not paid:
        return None
    first = min(paid, key=lambda invoice: invoice.get("paid_at") or 0)
    payment_id = str(first["payment_id"])[:64]
    if Invoice.objects.filter(payment_id=payment_id).exists():
        return None
    if client.fetch_payment(payment_id).get("status") != "captured":
        return None
    return (
        payment_id,
        checkout.recurring_charge_paise,
        str(first.get("id") or "")[:64],
        services.timestamp_to_datetime(first.get("paid_at")),
        services.timestamp_to_datetime(first.get("billing_end")),
    )


def take_over(
    checkout_pk,
    *,
    paid: bool,
    entity: dict | None = None,
    first_charge=None,
    now: datetime | None = None,
) -> bool:
    """Make an approved plan change the workspace's subscription from its ``starts_at`` (the
    old period's end), with no gap. Idempotent.

    With ``paid`` (its first charge is captured) it is ``active`` for its period (Razorpay's,
    from ``entity``, else one interval); ``first_charge`` (from :func:`change_first_charge`)
    is invoiced for that period, once (keyed on its payment id). Otherwise it is ``pending``
    only for the fixed payment grace from ``starts_at``; the hourly task halts it if the
    charge never comes."""
    now = now or timezone.now()
    with transaction.atomic():
        checkout = (
            AutopayCheckout.objects.select_for_update(of=("self",))
            .select_related("plan", "workspace")
            .filter(pk=checkout_pk)
            .first()
        )
        if (
            checkout is None
            or checkout.status != CheckoutStatus.AUTHENTICATED
            or not checkout.is_scheduled
            or checkout.applied_at is not None
            # Only from its start; a captured first charge may be seen a few minutes early
            # (clocks), never more.
            or checkout.starts_at > now + (CHARGE_CLOCK_SKEW if paid else timedelta(0))
        ):
            return False
        subscription = services.get_subscription(checkout.workspace, for_update=True)
        old_id = subscription.razorpay_subscription_id
        if (old_id or "") != checkout.replaces_razorpay_subscription_id:
            # The workspace moved on since the change was approved (another plan was paid):
            # the change is dropped and cancelled at Razorpay.
            checkout.status = CheckoutStatus.ABANDONED
            checkout.save(update_fields=["status", "updated_at"])
            refund_kept_charge(checkout, "dropped_change")
            transaction.on_commit(partial(cancel_at_razorpay, checkout.razorpay_subscription_id))
            logger.warning(
                "Plan change %s dropped: workspace %s is on %s, not %s",
                checkout.razorpay_subscription_id,
                checkout.workspace_id,
                old_id,
                checkout.replaces_razorpay_subscription_id or "(none)",
            )
            return False
        kept = _kept_charge(checkout)
        if first_charge is None and kept is not None:
            # The early first charge kept from its webhook (Razorpay's invoices unread): it is
            # the captured payment of exactly this change's amount, so the change is paid.
            first_charge, paid = kept, True
        transitions.apply_change(
            subscription,
            razorpay_subscription_id=checkout.razorpay_subscription_id,
            plan=checkout.plan,
            interval=checkout.interval,
            starts_at=checkout.starts_at,
            paid=paid,
            period_end=services.period_end_after(checkout.starts_at, checkout.interval),
            now=now,
        )
        if paid and entity:
            services.apply_period(subscription, entity)
        charge = first_charge if paid else None
        if charge is not None:
            transitions.record_charge(subscription, charge[3] or now)
        subscription.save()
        if charge is not None:
            # A first charge taken early (its webhook couldn't apply it yet) or whose webhook
            # was lost: invoiced now, for the period it pays.
            services.create_paid_invoice(
                subscription=subscription,
                payment_id=charge[0],
                issued_at=now,
                period_start=subscription.current_period_start,
                period_end=subscription.current_period_end,
                razorpay_invoice_id=charge[2],
                amount_paid_paise=charge[1],
            )
        checkout.applied_at = now
        checkout.save(update_fields=["applied_at", "updated_at"])
    entitlements.clear_cache(checkout.workspace)
    logger.info(
        "Workspace %s moved from %s to %s (%s, %s)",
        checkout.workspace_id,
        old_id,
        checkout.razorpay_subscription_id,
        checkout.plan_id,
        checkout.interval,
    )
    return True


def drop_change(checkout_pk) -> bool:
    """Drop a plan change that hasn't started (abandoned); an early first charge kept on it is
    refunded. The caller cancels it at Razorpay if needed. Returns True when dropped now."""
    with transaction.atomic():
        locked = AutopayCheckout.objects.select_for_update(of=("self",)).filter(pk=checkout_pk)
        checkout = locked.first()
        if (
            checkout is None
            or checkout.applied_at is not None
            or checkout.status not in (CheckoutStatus.CREATED, CheckoutStatus.AUTHENTICATED)
        ):
            return False
        checkout.status = CheckoutStatus.ABANDONED
        checkout.save(update_fields=["status", "updated_at"])
        refund_kept_charge(checkout, "dropped_change")
    return True


def cancel_pending_changes(workspace) -> int:
    """Drop the workspace's plan changes that haven't started (cancelled at Razorpay)."""
    ids = []
    with transaction.atomic():
        for checkout in _scheduled_siblings(
            workspace.pk, statuses=(CheckoutStatus.CREATED, CheckoutStatus.AUTHENTICATED)
        ):
            checkout.status = CheckoutStatus.ABANDONED
            checkout.save(update_fields=["status", "updated_at"])
            refund_kept_charge(checkout, "dropped_change")
            ids.append(checkout.razorpay_subscription_id)
    for razorpay_id in ids:
        services._cancel_quietly(razorpay_id)
    return len(ids)


def offer_month(subscription: Subscription, *, now: datetime | None = None) -> dict | None:
    """``Subscription.offer_month``: while the current period is the discounted first month
    (offer confirmed, no full charge yet)."""
    now = now or timezone.now()
    if not subscription.razorpay_subscription_id or subscription.status != Status.ACTIVE:
        return None
    checkout = AutopayCheckout.objects.filter(
        razorpay_subscription_id=subscription.razorpay_subscription_id,
        status=CheckoutStatus.AUTHENTICATED,
        discount_percent__isnull=False,
    ).first()
    if (
        checkout is None
        or checkout.first_period_end is None
        or now >= checkout.first_period_end
        or subscription.current_period_end != checkout.first_period_end
    ):
        return None
    return {
        "discount_percent": checkout.discount_percent,
        "paid_paise": checkout.first_charge_paise,
    }


def scheduled_plan(subscription: Subscription) -> dict | None:
    """``Subscription.scheduled_plan``: an approved plan change waiting to start."""
    change = pending_change(subscription.workspace)
    if change is None:
        return None
    return {"plan_id": change.plan_id, "interval": change.interval, "starts_at": change.starts_at}


def in_offer_month(subscription: Subscription, now: datetime) -> bool:
    """Auto-pay approved with the first-month offer and no full charge yet."""
    if not subscription.razorpay_subscription_id or subscription.status != Status.ACTIVE:
        return False
    checkout = AutopayCheckout.objects.filter(
        razorpay_subscription_id=subscription.razorpay_subscription_id,
        status=CheckoutStatus.AUTHENTICATED,
        discount_percent__isnull=False,
    ).first()
    return bool(
        checkout is not None and checkout.first_period_end and now < checkout.first_period_end
    )


def next_charge(subscription: Subscription) -> dict | None:
    """``Subscription.next_charge``: the next automatic charge, if any."""
    change = pending_change(subscription.workspace)
    if change is not None:
        return {"at": change.starts_at, "amount_paise": change.recurring_charge_paise}
    if (
        subscription.status not in (Status.ACTIVE, Status.PENDING)
        or not subscription.is_autopay
        or subscription.cancel_at_period_end
        or subscription.current_period_end is None
        or not subscription.razorpay_subscription_id
        or subscription.checkout_in_progress
    ):
        return None
    checkout = AutopayCheckout.objects.filter(
        razorpay_subscription_id=subscription.razorpay_subscription_id
    ).first()
    if checkout is not None:
        amount = checkout.recurring_charge_paise
    else:
        try:
            amount = prices.razorpay_plan(subscription.plan, subscription.interval).amount_paise
        except (prices.PlanPriceNotConfigured, razorpay.RazorpayError):
            return None
    return {"at": subscription.current_period_end, "amount_paise": amount}


# --- Scheduled work -------------------------------------------------------------------------


def _captured_payment(checkout: AutopayCheckout) -> razorpay.FirstPayment | None:
    """Any captured payment on the checkout's invoices (paid or not)."""
    client = razorpay.get_razorpay_client()
    for invoice in client.fetch_subscription_invoices(checkout.razorpay_subscription_id):
        payment_id = invoice.get("payment_id")
        if not payment_id:
            continue
        payment = client.fetch_payment(str(payment_id)[:64])
        if payment.get("status") == "captured":
            amount = payment.get("amount")
            created_at = payment.get("created_at")
            return razorpay.FirstPayment(
                str(payment_id)[:64],
                amount if isinstance(amount, int) else 0,
                "",
                created_at if isinstance(created_at, int) else None,
            )
    return None


def reconcile(*, now: datetime | None = None) -> dict[str, int]:
    """Every 10 minutes: settle checkouts still ``created`` after 30 minutes. Approved ones are
    confirmed. A captured payment without a valid mandate is refunded once Razorpay has ended
    the subscription, or an hour after the payment (UPI mandates can register late); nothing
    paid after 24 hours is abandoned. Checkouts we gave up on are cancelled at Razorpay until it
    confirms. Also refunds trial orders paid twice. One bad row never stops the others."""
    now = now or timezone.now()
    counts = {
        "confirmed": 0,
        "refunded": 0,
        "abandoned": 0,
        "cancelled": 0,
        "trial_refunds": 0,
        "stray_refunds": 0,
    }
    stale = AutopayCheckout.objects.filter(
        status=CheckoutStatus.CREATED, created_at__lte=now - RECONCILE_AFTER
    ).select_related("plan", "workspace")
    for checkout in stale:
        try:
            outcome = _reconcile_one(checkout, now)
        except razorpay.RazorpayError as exc:
            logger.warning(
                "Could not reconcile checkout %s: %s", checkout.razorpay_subscription_id, exc
            )
            continue
        except Exception:
            logger.exception("Reconciling checkout %s failed", checkout.razorpay_subscription_id)
            continue
        if outcome in counts:
            counts[outcome] += 1
    for checkout in giving_up_not_cancelled():
        try:
            if cancel_at_razorpay(checkout.razorpay_subscription_id):
                counts["cancelled"] += 1
        except Exception:
            logger.exception("Cancelling %s failed", checkout.razorpay_subscription_id)
    for subscription_pk in Subscription.objects.filter(
        ended_by_admin_at__isnull=False,
        razorpay_cancelled_at__isnull=True,
        razorpay_subscription_id__isnull=False,
    ).values_list("pk", flat=True):
        try:
            if cancel_admin_ended(subscription_pk):
                counts["cancelled"] += 1
        except Exception:
            logger.exception("Cancelling the subscription of %s failed", subscription_pk)
    for checkout in replaced_not_cancelled():
        try:
            if cancel_replaced(checkout.pk):
                counts["cancelled"] += 1
        except Exception:
            logger.exception("Cancelling %s failed", checkout.replaces_razorpay_subscription_id)
    for stray in StrayPayment.objects.filter(refund_id=""):
        try:
            if refund_stray_payment(stray.payment_id):
                counts["stray_refunds"] += 1
        except razorpay.RazorpayError as exc:
            logger.warning("Could not refund stray payment %s: %s", stray.payment_id, exc)
        except Exception:
            logger.exception("Refunding stray payment %s failed", stray.payment_id)
    for order in trial.unrefunded_duplicate_orders():
        try:
            if trial.refund_trial_order(order.pk):
                counts["trial_refunds"] += 1
        except razorpay.RazorpayError as exc:
            logger.warning("Could not refund trial order %s: %s", order.order_id, exc)
        except Exception:
            logger.exception("Refunding trial order %s failed", order.order_id)
    if any(counts.values()):
        logger.info("Reconciled auto-pay checkouts: %s", counts)
    return counts


def _reconcile_one(checkout: AutopayCheckout, now: datetime) -> str | None:
    if checkout.first_payment_id and checkout.problem.startswith(REFUND_PREFIX):
        reason = checkout.problem.removeprefix(REFUND_PREFIX).strip()
        return "refunded" if refund_checkout(checkout.pk, reason) else None
    if checkout.problem:
        return None  # an amount mismatch, left for the owner (cancelled at Razorpay)
    client = razorpay.get_razorpay_client()
    try:
        entity = client.fetch_subscription(checkout.razorpay_subscription_id)
    except razorpay.RazorpayError as exc:
        if exc.status_code in (400, 404) and checkout.created_at <= now - ABANDON_AFTER:
            _abandon(checkout.pk, now)
            return "abandoned"
        raise
    status = entity.get("status")
    if status in services.RAZORPAY_ACTIVE_STATUSES:
        outcome = confirm(checkout, entity, now=now)
        if outcome == "confirmed":
            return "confirmed"
        if outcome == "ignored":
            # Dropped while it was being confirmed (a newer tab): its payment is refunded.
            payment = _captured_payment(checkout)
            if payment is not None and refund_dropped_payment(checkout.pk, payment.payment_id):
                return "refunded"
            return None
        if outcome in ("superseded", "refunding"):
            checkout.refresh_from_db()
            if not checkout.first_payment_id:
                # Full price: Razorpay charged the plan amount itself at approval.
                payment = _captured_payment(checkout)
                if payment is None:
                    _abandon(checkout.pk, now)
                    return "abandoned"
                _record_refund(checkout.pk, payment.payment_id, "superseded")
            reason = checkout.problem.removeprefix(REFUND_PREFIX).strip() or "superseded"
            return "refunded" if refund_checkout(checkout.pk, reason) else None
        if outcome == "waiting" and checkout.created_at <= now - ABANDON_AFTER:
            logger.error(
                "Checkout %s approved over a day ago but its first payment isn't paid",
                checkout.razorpay_subscription_id,
            )
        return None
    payment = _captured_payment(checkout)
    if payment is not None:
        paid_long_ago = payment.created_at is not None and payment.created_at <= int(
            (now - REFUND_UNAPPROVED_AFTER).timestamp()
        )
        if status not in ENDED_RAZORPAY_STATUSES and not paid_long_ago:
            return None  # the mandate may still be registering
        if not _record_refund(checkout.pk, payment.payment_id, "mandate_not_valid"):
            return None
        return "refunded" if refund_checkout(checkout.pk, "mandate_not_valid") else None
    if checkout.created_at <= now - ABANDON_AFTER:
        _abandon(checkout.pk, now, cancel=status == "created")
        return "abandoned"
    return None


def _record_refund(checkout_pk, payment_id: str, reason: str) -> bool:
    with transaction.atomic():
        locked = AutopayCheckout.objects.select_for_update().get(pk=checkout_pk)
        if locked.status != CheckoutStatus.CREATED:
            return False
        locked.first_payment_id = locked.first_payment_id or payment_id
        locked.problem = f"{REFUND_PREFIX} {reason}"
        locked.save(update_fields=["first_payment_id", "problem", "updated_at"])
    return True


def _abandon(checkout_pk, now: datetime, *, cancel: bool = True) -> None:
    with transaction.atomic():
        checkout = AutopayCheckout.objects.select_for_update().get(pk=checkout_pk)
        if checkout.status != CheckoutStatus.CREATED:
            return
        checkout.status = CheckoutStatus.ABANDONED
        checkout.save(update_fields=["status", "updated_at"])
        subscription = services.get_subscription(checkout.workspace, for_update=True)
        if (
            subscription.razorpay_subscription_id == checkout.razorpay_subscription_id
            and subscription.checkout_in_progress
        ):
            services.abandon_checkout(subscription, keep_trial=True, now=now)
            subscription.save()
        if cancel:
            transaction.on_commit(
                partial(services._cancel_quietly, checkout.razorpay_subscription_id)
            )
    entitlements.clear_cache(checkout.workspace)


def end_cancelled_autopay(*, now: datetime | None = None) -> dict[str, int]:
    """Hourly: approved plan changes whose start has come take over; auto-pay plans cancelled
    at period end whose period is over (and whose Razorpay subscription has ended) become
    ``cancelled``."""
    now = now or timezone.now()
    counts = {
        "changed": 0,
        "cancelled": 0,
        "dropped": 0,
        "halted": 0,
        "renewed": 0,
        "grace": 0,
        "expired": 0,
        "unchanged": 0,
        "deferred": 0,
        "period_recorded": 0,
        "period_unknown": 0,
    }
    client = razorpay.get_razorpay_client()
    due = AutopayCheckout.objects.filter(
        status=CheckoutStatus.AUTHENTICATED,
        starts_at__isnull=False,
        starts_at__lte=now,
        applied_at__isnull=True,
    )
    for checkout in list(due):
        try:
            remote = client.fetch_subscription(checkout.razorpay_subscription_id)
            remote_status = remote.get("status")
        except razorpay.RazorpayError as exc:
            if exc.status_code in (400, 404):
                remote, remote_status = {}, "unknown"  # Razorpay doesn't know it: dropped
            elif now >= checkout.starts_at + services.PAYMENT_GRACE:
                # Unreachable for a whole grace: it takes over unpaid, so its grace ends it.
                logger.warning("Plan change %s unchecked for a grace: taking over", checkout.pk)
                if take_over(checkout.pk, paid=False, now=now):
                    counts["changed"] += 1
                continue
            else:
                logger.warning("Could not check plan change %s: %s", checkout.pk, exc)
                continue  # the old plan stays until the next run
        if remote_status == "unknown":
            drop_change(checkout.pk)
            counts["dropped"] += 1
            continue
        if remote_status in ENDED_RAZORPAY_STATUSES or remote_status == "halted":
            # Its mandate failed or ended at Razorpay: dropped; the old plan then ends below.
            drop_change(checkout.pk)
            cancel_at_razorpay(checkout.razorpay_subscription_id)
            counts["dropped"] += 1
            continue
        paid = remote_status == "active" and not services.entity_unpaid(remote)
        first_charge = None
        if paid:
            try:
                first_charge = change_first_charge(checkout)
            except razorpay.RazorpayError as exc:
                if now < checkout.starts_at + GRACE_CHECK_LIMIT:
                    # The old plan (paid, cancelled at its period end) stays until next hour.
                    logger.warning("Could not check plan change %s's charge: %s", checkout.pk, exc)
                    counts["deferred"] += 1
                    continue
                logger.error("Plan change %s taken over without its invoice: %s", checkout.pk, exc)
        if take_over(
            checkout.pk,
            paid=paid,
            entity=remote if paid else None,
            first_charge=first_charge,
            now=now,
        ):
            counts["changed"] += 1

    # An active auto-pay plan with no period end (older code, or a Razorpay entity without
    # dates) is never seen by the safety net below: Razorpay's running period is recorded when
    # it shows one paid. Nothing else changes here; access is never ended by this step.
    for subscription_pk in Subscription.objects.filter(
        Q(provider=BillingProvider.RAZORPAY) | Q(provider=""),
        status=Status.ACTIVE,
        prepaid=False,
        razorpay_subscription_id__isnull=False,
        current_period_end__isnull=True,
    ).values_list("pk", flat=True):
        try:
            counts[_record_missing_period(subscription_pk, now)] += 1
        except Exception:
            logger.exception("Recording the period of %s failed", subscription_pk)

    # Safety net: an auto-pay period that ended over 2 hours ago with no renewal recorded (its
    # webhooks may never come) is checked at Razorpay. A newer paid cycle is recorded; anything
    # else starts the grace from the period end, so access never outlasts it.
    overdue = Subscription.objects.filter(
        Q(provider=BillingProvider.RAZORPAY) | Q(provider=""),
        status=Status.ACTIVE,
        prepaid=False,
        cancel_at_period_end=False,
        razorpay_subscription_id__isnull=False,
        activated_at__isnull=False,
        current_period_end__lt=now - OVERDUE_AFTER,
    )
    for subscription in list(overdue):
        if pending_change(subscription.workspace) is not None:
            continue
        try:
            counts[_check_overdue(subscription.pk, now)] += 1
        except Exception:
            logger.exception("Checking overdue %s failed", subscription.pk)

    # A retrying plan that has no deadline (set by older code during a rolling deploy, or
    # missed by the backfill migration) gets one, so it can't stay pending for ever.
    for subscription in Subscription.objects.filter(
        status=Status.PENDING, activated_at__isnull=False, payment_grace_ends_at__isnull=True
    ):
        with transaction.atomic():
            locked = Subscription.objects.select_for_update().get(pk=subscription.pk)
            if locked.payment_grace_ends_at is None and transitions.start_payment_grace(
                locked, now=now, deadline=now + services.PAYMENT_GRACE
            ):
                locked.save()
                counts["grace"] += 1

    # Failed renewals (and changes whose first charge never came) end at their fixed grace,
    # unless Razorpay shows the retry was paid.
    for subscription in list(
        Subscription.objects.filter(status=Status.PENDING, payment_grace_ends_at__lte=now)
    ):
        try:
            counts[_end_grace(subscription.pk, now)] += 1
        except Exception:
            logger.exception("Ending the grace of %s failed", subscription.pk)

    # Auto-pay rows from before ``provider`` existed have it blank.
    ended = Subscription.objects.filter(
        Q(provider=BillingProvider.RAZORPAY) | Q(provider=""),
        status=Status.ACTIVE,
        prepaid=False,
        cancel_at_period_end=True,
        current_period_end__lte=now,
        razorpay_subscription_id__isnull=False,
    )
    for subscription in ended:
        if pending_change(subscription.workspace) is not None:
            continue
        try:
            remote = client.fetch_subscription(subscription.razorpay_subscription_id)
            remote_status = remote.get("status")
        except razorpay.RazorpayError as exc:
            if exc.status_code not in (400, 404):
                logger.warning("Could not check %s: %s", subscription.razorpay_subscription_id, exc)
                continue
            remote_status = "cancelled"
        if remote_status not in ENDED_RAZORPAY_STATUSES | NOT_CHARGING_STATUSES:
            continue
        updated = transitions.end_access_rows(
            Subscription.objects.filter(
                pk=subscription.pk, status=Status.ACTIVE, cancel_at_period_end=True
            ),
            Status.CANCELLED,
            now=now,
        )
        counts["cancelled"] += updated
    if any(counts.values()):
        logger.info("Ended or changed auto-pay plans: %s", counts)
    return counts


# --- Checkouts we gave up on ----------------------------------------------------------------


def cancel_at_razorpay(razorpay_subscription_id: str) -> bool:
    """Cancel a Razorpay subscription now and record it on its checkout. Razorpay saying it has
    ended already (or doesn't know it) counts as done. Returns False when it must be retried
    (``reconcile`` retries recorded checkouts). Never raises."""
    client = razorpay.get_razorpay_client()
    try:
        client.cancel_subscription(razorpay_subscription_id, at_cycle_end=False)
    except razorpay.RazorpayError as exc:
        try:
            status = client.fetch_subscription(razorpay_subscription_id).get("status")
        except razorpay.RazorpayError as fetch_exc:
            status = "unknown" if fetch_exc.status_code in (400, 404) else None
        if status != "unknown" and status not in ENDED_RAZORPAY_STATUSES:
            logger.warning(
                "Could not cancel Razorpay subscription %s: %s", razorpay_subscription_id, exc
            )
            return False
    unconfirmed = AutopayCheckout.objects.filter(
        razorpay_subscription_id=razorpay_subscription_id, razorpay_cancelled_at__isnull=True
    )
    # Abandoned tabs whose cancel this call confirms: checked once for a payment that was
    # captured before the cancel and reached us by no other way.
    tabs = unconfirmed.filter(status=CheckoutStatus.ABANDONED, starts_at__isnull=True)
    tab_pks = list(tabs.values_list("pk", flat=True))
    unconfirmed.update(razorpay_cancelled_at=timezone.now(), updated_at=timezone.now())
    for checkout_pk in tab_pks:
        _refund_paid_cancelled_tab(checkout_pk)
    return True


def _refund_paid_cancelled_tab(checkout_pk) -> None:
    """An abandoned tab just confirmed cancelled at Razorpay: a payment captured on it before
    the cancel (its webhook lost, no Checkout return, no reconcile) is refunded, once
    (:func:`refund_dropped_payment`). Razorpay unreachable: the cancel is marked unconfirmed
    again, so ``reconcile`` repeats the cancel (harmless) and this check. Never raises."""
    checkout = AutopayCheckout.objects.filter(pk=checkout_pk).first()
    if checkout is None:
        return
    try:
        payment = _captured_payment(checkout)
        if payment is not None:
            refund_dropped_payment(checkout.pk, payment.payment_id)
    except razorpay.RazorpayError as exc:
        if exc.status_code in (400, 404):
            return  # Razorpay doesn't know it (or its payment): nothing to refund
        AutopayCheckout.objects.filter(pk=checkout_pk).update(
            razorpay_cancelled_at=None, updated_at=timezone.now()
        )
        logger.warning(
            "Could not check cancelled tab %s for a payment: %s",
            checkout.razorpay_subscription_id,
            exc,
        )
    except Exception:
        logger.exception("Checking cancelled tab %s failed", checkout.razorpay_subscription_id)


def _check_overdue(subscription_pk, now: datetime) -> str:
    """One overdue auto-pay period (see ``end_cancelled_autopay``). Returns the count key."""
    subscription = Subscription.objects.get(pk=subscription_pk)
    razorpay_id = subscription.razorpay_subscription_id
    cycle_start = subscription.current_period_end
    remote, renewal = None, None
    try:
        remote, renewal = _remote_renewal(subscription, cycle_start)
    except razorpay.RazorpayError as exc:
        logger.warning("Could not check overdue %s: %s", razorpay_id, exc)
    with transaction.atomic():
        subscription = services.get_subscription(subscription.workspace, for_update=True)
        if (
            subscription.status != Status.ACTIVE
            or subscription.razorpay_subscription_id != razorpay_id
            or subscription.current_period_end != cycle_start
            or subscription.current_period_end is None
            or subscription.current_period_end >= now - OVERDUE_AFTER
        ):
            return "unchanged"
        if renewal is not None:
            _record_renewal(subscription, remote, renewal, cycle_start, now)
            return "renewed"
        if remote is not None and remote.get("status") in ENDED_RAZORPAY_STATUSES:
            transitions.end_access(subscription, Status.EXPIRED, now=now)
            subscription.save()
            return "expired"
        transitions.start_payment_grace(
            subscription, now=now, failed_at=subscription.current_period_end
        )
        subscription.save()
        logger.warning("Auto-pay %s overdue with no renewal recorded; grace started", razorpay_id)
        return "grace"


# A row whose period end stays unknown raises one alert (an error log) a day, in seconds.
NO_END_ALERT_EVERY = 24 * 60 * 60


def _record_missing_period(subscription_pk, now: datetime) -> str:
    """An active auto-pay plan without a period end (see ``end_cancelled_autopay``): Razorpay's
    running period is recorded when Razorpay shows it paid (``active`` with a paid cycle,
    ending in the future), so the usual renewal checks apply from its end. Anything else is
    left as it is and logged for the owner: this never ends or shortens access. Returns the
    count key."""
    subscription = Subscription.objects.get(pk=subscription_pk)
    razorpay_id = subscription.razorpay_subscription_id
    try:
        remote = razorpay.get_razorpay_client().fetch_subscription(razorpay_id)
    except razorpay.RazorpayError as exc:
        logger.warning("Could not fetch %s to record its period: %s", razorpay_id, exc)
        return "period_unknown"
    start = services.timestamp_to_datetime(remote.get("current_start"))
    end = services.timestamp_to_datetime(remote.get("current_end"))
    paid_count = remote.get("paid_count")
    paid = (
        remote.get("status") == "active"
        and isinstance(paid_count, int)
        and not isinstance(paid_count, bool)
        and paid_count >= 1
    )
    if not paid or end is None or end <= now or (start is not None and start >= end):
        # An error (alert) at most once a day per row; a warning on the other hourly runs.
        first_today = cache.add(f"billing:no-period-end:{subscription_pk}", 1, NO_END_ALERT_EVERY)
        logger.log(
            logging.ERROR if first_today else logging.WARNING,
            "Active auto-pay %s of workspace %s has no period end, and Razorpay shows no paid "
            "period running (status %r, paid_count %r, current_end %r): left for the owner",
            razorpay_id,
            subscription.workspace_id,
            remote.get("status"),
            paid_count,
            remote.get("current_end"),
        )
        return "period_unknown"
    with transaction.atomic():
        locked = services.get_subscription(subscription.workspace, for_update=True)
        if (
            locked.status != Status.ACTIVE
            or locked.razorpay_subscription_id != razorpay_id
            or locked.current_period_end is not None
        ):
            return "unchanged"
        if start is not None:
            locked.current_period_start = start
        locked.current_period_end = end
        locked.save(update_fields=["current_period_start", "current_period_end", "updated_at"])
    logger.warning("Recorded Razorpay's period of %s (until %s)", razorpay_id, end.isoformat())
    return "period_recorded"


# How far before the expected cycle start a renewal's invoice may begin (clocks, rounding).
CYCLE_TOLERANCE = timedelta(hours=1)
# How long past a grace an unreachable Razorpay may delay ending it.
GRACE_CHECK_LIMIT = timedelta(hours=24)


def _expected_charge(subscription: Subscription) -> int | None:
    """What one cycle of the workspace's auto-pay plan costs (GST-inclusive): the checkout's
    snapshot, else the Razorpay plan's amount; None when unknown."""
    checkout = AutopayCheckout.objects.filter(
        razorpay_subscription_id=subscription.razorpay_subscription_id
    ).first()
    if checkout is not None:
        return checkout.recurring_charge_paise
    try:
        return prices.razorpay_plan(subscription.plan, subscription.interval).amount_paise
    except (prices.PlanPriceNotConfigured, razorpay.RazorpayError):
        return None


def _remote_renewal(subscription: Subscription, cycle_start: datetime):
    """``(remote entity, renewal)``: Razorpay's subscription and the payment for the cycle that
    starts at ``cycle_start``, if Razorpay has one we haven't recorded. Raises
    ``RazorpayError`` when Razorpay can't be reached."""
    client = razorpay.get_razorpay_client()
    razorpay_id = subscription.razorpay_subscription_id
    remote = client.fetch_subscription(razorpay_id)
    renewal = _unrecorded_paid_invoice(
        client, razorpay_id, cycle_start=cycle_start, amount=_expected_charge(subscription)
    )
    return remote, renewal


def _record_renewal(subscription, remote, renewal, cycle_start: datetime, now: datetime) -> None:
    """Record a renewal whose webhook never came: its invoice and its period. Saves."""
    payment_id, amount, invoice_id, paid_at, billing_end = renewal
    remote_end = services.timestamp_to_datetime((remote or {}).get("current_end"))
    period_start = cycle_start
    period_end = billing_end or remote_end
    if period_end is None or period_end <= period_start:
        period_end = services.period_end_after(period_start, subscription.interval)
    transitions.grant_paid_period(
        subscription,
        now=now,
        period_start=period_start,
        period_end=period_end,
        charged_at=paid_at or now,
    )
    subscription.save()
    services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment_id,
        issued_at=now,
        period_start=period_start,
        period_end=period_end,
        razorpay_invoice_id=invoice_id,
        amount_paid_paise=amount,
    )
    logger.warning(
        "Recorded a renewal of %s whose webhook never came", subscription.razorpay_subscription_id
    )


def _unrecorded_paid_invoice(
    client, razorpay_id: str, *, cycle_start: datetime | None, amount: int | None
):
    """The paid invoice, with a captured payment we haven't invoiced yet, for the cycle that
    starts at ``cycle_start`` (its billing start, else its payment, no earlier than that) and
    of exactly ``amount``: ``(payment_id, amount, invoice_id, paid_at, billing_end)`` or None.
    An older cycle's payment never pays a new one; an unknown amount or cycle matches nothing."""
    from .models import Invoice

    if cycle_start is None or amount is None:
        return None
    earliest = int((cycle_start - CYCLE_TOLERANCE).timestamp())
    paid = [
        invoice
        for invoice in client.fetch_subscription_invoices(razorpay_id)
        if invoice.get("status") == "paid" and invoice.get("payment_id")
    ]
    paid.sort(key=lambda invoice: invoice.get("paid_at") or 0, reverse=True)
    for invoice in paid:
        started = invoice.get("billing_start") or invoice.get("paid_at")
        if not isinstance(started, int) or isinstance(started, bool) or started < earliest:
            continue
        if invoice.get("amount_paid") != amount:
            continue
        payment_id = str(invoice["payment_id"])[:64]
        if Invoice.objects.filter(payment_id=payment_id).exists():
            continue
        if client.fetch_payment(payment_id).get("status") != "captured":
            continue
        return (
            payment_id,
            amount,
            str(invoice.get("id") or "")[:64],
            services.timestamp_to_datetime(invoice.get("paid_at")),
            services.timestamp_to_datetime(invoice.get("billing_end")),
        )
    return None


def _end_grace(subscription_pk, now: datetime) -> str:
    """A grace that has run out: Razorpay is asked first, so a retry that was paid (its
    webhook lost) is recorded instead of halting a paying customer. Razorpay unreachable: tried
    again next hour, and halted anyway once the grace is 24 hours past."""
    subscription = Subscription.objects.get(pk=subscription_pk)
    deadline = subscription.payment_grace_ends_at
    # The cycle the failed charge was for: a plan change's start, else the paid period's end.
    if subscription.current_period_end == deadline:
        cycle_start = subscription.current_period_start
    else:
        cycle_start = subscription.current_period_end
    remote, renewal, reachable = None, None, True
    if subscription.razorpay_subscription_id:
        try:
            remote, renewal = _remote_renewal(subscription, cycle_start)
        except razorpay.RazorpayError as exc:
            # Razorpay answering that it doesn't know the subscription is an answer: no payment.
            reachable = exc.status_code in (400, 404)
            logger.warning("Could not check %s at its grace end: %s", subscription.pk, exc)
    if not reachable and now < deadline + GRACE_CHECK_LIMIT:
        return "deferred"
    with transaction.atomic():
        subscription = services.get_subscription(subscription.workspace, for_update=True)
        if subscription.status != Status.PENDING or subscription.payment_grace_ends_at != deadline:
            return "unchanged"
        if renewal is not None:
            _record_renewal(subscription, remote, renewal, cycle_start, now)
            return "renewed"
        transitions.end_access(subscription, Status.HALTED, now=now)
        subscription.save()
        return "halted"


def cancel_admin_ended(subscription_pk) -> bool:
    """Cancel the Razorpay subscription of a row whose access was ended in admin, and record
    it; retried by ``reconcile`` until Razorpay confirms."""
    subscription = Subscription.objects.filter(pk=subscription_pk).first()
    if subscription is None or not subscription.razorpay_subscription_id:
        return False
    if subscription.is_prepaid or subscription.razorpay_cancelled_at is not None:
        return False
    if not cancel_at_razorpay(subscription.razorpay_subscription_id):
        return False
    Subscription.objects.filter(pk=subscription_pk, razorpay_cancelled_at__isnull=True).update(
        razorpay_cancelled_at=timezone.now(), updated_at=timezone.now()
    )
    return True


def cancel_replaced(checkout_pk) -> bool:
    """Cancel the subscription a paid checkout replaced (a plan that was retrying a charge)
    and record it; retried by ``reconcile`` until Razorpay confirms."""
    checkout = AutopayCheckout.objects.filter(pk=checkout_pk).first()
    if checkout is None or not checkout.replaces_razorpay_subscription_id:
        return False
    replaced = checkout.replaces_razorpay_subscription_id
    if not cancel_at_razorpay(replaced):
        return False
    AutopayCheckout.objects.filter(pk=checkout_pk, replaced_cancelled_at__isnull=True).update(
        replaced_cancelled_at=timezone.now(), updated_at=timezone.now()
    )
    return True


def replaced_not_cancelled():
    """Checkouts whose replaced subscription isn't confirmed cancelled and is no workspace's
    subscription any more (a confirmed replacement, or an older checkout superseded)."""
    current = Subscription.objects.filter(razorpay_subscription_id__isnull=False).values(
        "razorpay_subscription_id"
    )
    return (
        AutopayCheckout.objects.exclude(replaces_razorpay_subscription_id="")
        .filter(replaced_cancelled_at__isnull=True, starts_at__isnull=True)
        .exclude(replaces_razorpay_subscription_id__in=current)
    )


def giving_up_not_cancelled():
    """Checkouts we gave up on (abandoned, refunded, refund due or mismatched) whose Razorpay
    subscription isn't confirmed cancelled yet; never a workspace's live subscription."""
    # Live = a plan Razorpay activated (a checkout still in progress isn't).
    live = Subscription.objects.filter(
        status__in=(Status.ACTIVE, Status.PENDING, Status.HALTED),
        razorpay_subscription_id__isnull=False,
        activated_at__isnull=False,
    ).values("razorpay_subscription_id")
    current = Subscription.objects.filter(razorpay_subscription_id__isnull=False).values(
        "razorpay_subscription_id"
    )
    # An approved checkout that no workspace uses any more (replaced by another plan), except
    # a plan change still waiting to start.
    superseded_approved = (
        Q(status=CheckoutStatus.AUTHENTICATED)
        & ~Q(razorpay_subscription_id__in=current)
        & (Q(starts_at__isnull=True) | Q(applied_at__isnull=False))
    )
    return (
        AutopayCheckout.objects.filter(razorpay_cancelled_at__isnull=True)
        .filter(
            Q(status__in=(CheckoutStatus.ABANDONED, CheckoutStatus.REFUNDED))
            | (Q(status=CheckoutStatus.CREATED) & ~Q(problem=""))
            | superseded_approved
        )
        .exclude(razorpay_subscription_id__in=live)
    )


def is_mismatched(checkout: AutopayCheckout) -> bool:
    return checkout.problem.startswith(MISMATCH_PREFIX)


def stray_event(checkout: AutopayCheckout, event_type: str, payload) -> str:
    """An approval or charge on a checkout we gave up on (abandoned, refunded or mismatched):
    it must not charge. Cancel it at Razorpay and refund the charge of this event, if any. The
    mismatched first payment itself is left for the owner."""
    logger.error(
        "Razorpay %s for %s checkout %s of workspace %s: cancelling%s",
        event_type,
        checkout.status,
        checkout.razorpay_subscription_id,
        checkout.workspace_id,
        " and refunding the charge" if event_type == "subscription.charged" else "",
    )
    transaction.on_commit(partial(cancel_at_razorpay, checkout.razorpay_subscription_id))
    payment_id = _captured_payment_id(payload)
    # The checkout's own first payment is left for the owner (mismatched) or refunded by
    # ``refund_checkout`` (a refund decided or done); any other payment is refunded here.
    handled_elsewhere = payment_id == checkout.first_payment_id and (
        is_mismatched(checkout)
        or checkout.problem.startswith(REFUND_PREFIX)
        or checkout.status == CheckoutStatus.REFUNDED
    )
    if payment_id and not handled_elsewhere:
        record_stray_payment(
            payment_id,
            razorpay_subscription_id=checkout.razorpay_subscription_id,
            workspace_id=checkout.workspace_id,
            reason="abandoned_checkout",
        )
        return "refunding"
    return "ignored"


def refund_dropped_payment(checkout_pk, payment_id: str) -> bool:
    """A captured payment of this checkout's Razorpay subscription, found after the checkout
    was dropped (abandoned by a newer tab or by reconcile, or refunded for another payment)
    while it was being confirmed: never granted, so it is refunded as a stray payment, once.
    A plan change's mandate check is left to Razorpay (it refunds it by itself); its later
    charges reach ``stray_event``. Returns True when recorded. Raises ``RazorpayError``."""
    from .models import Invoice

    checkout = AutopayCheckout.objects.filter(pk=checkout_pk).first()
    if checkout is None or checkout.is_scheduled or not payment_id:
        return False
    dropped = checkout.status == CheckoutStatus.ABANDONED or (
        checkout.status == CheckoutStatus.REFUNDED and payment_id != checkout.first_payment_id
    )
    if not dropped or Invoice.objects.filter(payment_id=payment_id).exists():
        return False
    if razorpay.get_razorpay_client().fetch_payment(payment_id).get("status") != "captured":
        return False
    logger.error(
        "Payment %s on dropped checkout %s of workspace %s: refunding",
        payment_id,
        checkout.razorpay_subscription_id,
        checkout.workspace_id,
    )
    with transaction.atomic():
        record_stray_payment(
            payment_id,
            razorpay_subscription_id=checkout.razorpay_subscription_id,
            workspace_id=checkout.workspace_id,
            reason="abandoned_checkout",
        )
    return True


def _captured_payment_id(payload) -> str:
    container = payload.get("payload") if hasattr(payload, "get") else None
    item = container.get("payment") if isinstance(container, dict) else None
    payment = item.get("entity") if isinstance(item, dict) else None
    if not isinstance(payment, dict) or payment.get("status") != "captured":
        return ""
    payment_id = payment.get("id")
    return payment_id[:64] if isinstance(payment_id, str) else ""


def record_stray_payment(
    payment_id: str, *, razorpay_subscription_id: str, workspace_id, reason: str
) -> None:
    """Record a captured payment to refund (once; the reconcile task retries it) and queue the
    refund after commit."""
    StrayPayment.objects.get_or_create(
        payment_id=payment_id,
        defaults={
            "razorpay_subscription_id": razorpay_subscription_id[:64],
            "workspace_id": workspace_id,
            "reason": reason[:64],
        },
    )
    transaction.on_commit(partial(_queue_stray_refund, payment_id))


def stray_charge_on_replaced(razorpay_subscription_id: str, payload) -> str | None:
    """A captured charge on a Razorpay subscription that no workspace uses any more (a plan
    replaced by a newer one, or a checkout replaced by another tab): refund it and cancel the
    subscription. None when the id isn't one of ours."""
    payment_id = _captured_payment_id(payload)
    owner = (
        AutopayCheckout.objects.filter(razorpay_subscription_id=razorpay_subscription_id).first()
        or AutopayCheckout.objects.filter(
            replaces_razorpay_subscription_id=razorpay_subscription_id
        ).first()
    )
    if owner is None:
        return None
    if owner.razorpay_subscription_id == razorpay_subscription_id and (
        owner.is_scheduled and owner.applied_at is None and owner.status == "authenticated"
    ):
        return None  # an approved plan change charged early: not ours to refund (logged)
    logger.error(
        "Charge %s on replaced subscription %s of workspace %s: refunding and cancelling",
        payment_id or "-",
        razorpay_subscription_id,
        owner.workspace_id,
    )
    transaction.on_commit(partial(cancel_at_razorpay, razorpay_subscription_id))
    if not payment_id:
        return "ignored"
    record_stray_payment(
        payment_id,
        razorpay_subscription_id=razorpay_subscription_id,
        workspace_id=owner.workspace_id,
        reason="replaced_subscription",
    )
    return "refunding"


def _queue_stray_refund(payment_id: str) -> None:
    from .tasks import refund_stray_payment as task

    try:
        task.delay(payment_id)
    except Exception:
        logger.exception("Could not queue the refund of stray payment %s", payment_id)


def refund_stray_payment(payment_id: str) -> bool:
    """Refund a recorded stray payment in full, once (the row lock is held across the call so
    two runs can't both refund). Returns True when refunded now. Raises ``RazorpayError``,
    after recording it on the row."""
    with transaction.atomic():
        stray = StrayPayment.objects.select_for_update().filter(payment_id=payment_id).first()
        if stray is None or stray.refund_id:
            return False
        try:
            refund_id = trial.refund_in_full(
                payment_id,
                None,
                notes={
                    "reason": stray.reason,
                    "subscription_id": stray.razorpay_subscription_id,
                },
            )
        except razorpay.RazorpayError as exc:
            StrayPayment.objects.filter(pk=stray.pk).update(
                last_error=str(exc)[:255], updated_at=timezone.now()
            )
            raise
        stray.refund_id = refund_id[:64]
        stray.refunded_at = timezone.now()
        stray.last_error = ""
        stray.save(update_fields=["refund_id", "refunded_at", "last_error", "updated_at"])
    logger.warning("Refunded stray payment %s (%s): %s", payment_id, stray.reason, refund_id)
    return True
