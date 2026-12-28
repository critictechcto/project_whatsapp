"""Razorpay and Cashfree webhook processing.

Razorpay: the view verifies the signature; :func:`handle_delivery` deduplicates on the event id
and applies the event in one transaction. If processing raises, the event row rolls back too, the
view returns 500 and Razorpay retries. ``subscription.*`` events drive auto-pay subscriptions;
``order.paid`` fulfils a one-time (prepaid) order, idempotently, like verify does.

Cashfree: :func:`handle_cashfree_event` fulfils a paid billing order; ``services.fulfil_order``
locks the order, so a retry or a race with verify issues one invoice.
"""

import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from django.db import transaction
from django.utils import timezone

from . import entitlements, services, transitions
from .invoices import INDIA_TZ
from .models import (
    AutopayCheckout,
    BillingOrder,
    BillingProvider,
    Invoice,
    RazorpayEvent,
    Subscription,
)

logger = logging.getLogger(__name__)

Status = Subscription.Status
Handler = Callable[[Subscription, dict, Mapping[str, Any]], None]


def handle_delivery(event_id: str, payload: Mapping[str, Any]) -> str:
    """Process one delivery once. Returns ``duplicate``, ``processed``, ``ignored``, ``logged``
    or ``unknown_subscription`` (``duplicate`` too for an order another event already paid)."""
    event_type = payload.get("event")
    event_type = event_type[:64] if isinstance(event_type, str) else ""
    with transaction.atomic():
        event, created = RazorpayEvent.objects.get_or_create(
            event_id=event_id, defaults={"type": event_type, "payload": dict(payload)}
        )
        if not created:
            logger.info("Duplicate Razorpay event %s ignored", event_id)
            return "duplicate"
        outcome = process_event(event_type, payload)
        event.processed_at = timezone.now()
        event.save(update_fields=["processed_at", "updated_at"])
    return outcome


def process_event(event_type: str, payload: Mapping[str, Any]) -> str:
    if event_type == "payment.failed":
        payment = _entity(payload, "payment")
        logger.warning(
            "Razorpay payment %s failed (invoice %s, subscription %s, error %s)",
            payment.get("id"),
            payment.get("invoice_id"),
            payment.get("subscription_id"),
            payment.get("error_code"),
        )
        order_id = payment.get("order_id")
        if isinstance(order_id, str) and order_id:
            order = BillingOrder.objects.filter(
                provider=BillingProvider.RAZORPAY, order_id=order_id
            ).first()
            if order is not None:
                logger.warning(
                    "Payment for billing order %s (workspace %s) failed; the order stays open",
                    order.order_id,
                    order.workspace_id,
                )
        return "logged"

    if event_type == "order.paid":
        return _order_paid(payload)

    handler = SUBSCRIPTION_HANDLERS.get(event_type)
    if handler is None:
        logger.info("Razorpay event %r not handled", event_type)
        return "ignored"
    entity = _entity(payload, "subscription")
    razorpay_id = entity.get("id")
    if not isinstance(razorpay_id, str) or not razorpay_id:
        logger.warning("Razorpay %s event without a subscription id", event_type)
        return "ignored"
    checkout = (
        AutopayCheckout.objects.select_related("plan", "workspace")
        .filter(razorpay_subscription_id=razorpay_id)
        .first()
    )
    if checkout is not None:
        outcome = _checkout_event(event_type, checkout, entity, payload)
        if outcome is not None:
            return outcome
    subscription = (
        Subscription.objects.select_for_update(of=("self",))
        .select_related("plan", "workspace")
        .filter(razorpay_subscription_id=razorpay_id)
        .first()
    )
    if subscription is None:
        if event_type == "subscription.charged":
            from . import autopay

            outcome = autopay.stray_charge_on_replaced(razorpay_id, payload)
            if outcome is not None:
                return outcome
        logger.warning("Razorpay %s event for unknown subscription %s", event_type, razorpay_id)
        return "unknown_subscription"
    handler(subscription, entity, payload)
    entitlements.clear_cache(subscription.workspace)
    return "processed"


GRANTING_EVENTS = frozenset(
    {"subscription.authenticated", "subscription.activated", "subscription.charged"}
)


def _checkout_event(
    event_type: str, checkout: AutopayCheckout, entity: dict, payload: Mapping[str, Any]
) -> str | None:
    """A Razorpay subscription created by a recorded checkout. Returns the outcome when the
    event is fully handled here, or None to go on with the usual handler.

    An offer is granted only by :func:`autopay.confirm` (approved *and* its first payment
    captured for the snapshot amount), never by the usual handler. A plan change waits until
    its start; its first ``activated``/``charged`` makes it the workspace's subscription."""
    from . import autopay

    if event_type in GRANTING_EVENTS:
        if checkout.status == AutopayCheckout.Status.CREATED and autopay.is_mismatched(checkout):
            return autopay.stray_event(checkout, event_type, payload)
        if checkout.status == AutopayCheckout.Status.CREATED:
            charged = _entity(payload, "payment") if event_type == "subscription.charged" else None
            # Network calls (the first payment) before the row locks; a failure raises and
            # Razorpay retries the delivery.
            outcome = autopay.confirm(checkout, entity, charged_payment=charged)
            checkout.refresh_from_db()
            if checkout.status in (
                AutopayCheckout.Status.ABANDONED,
                AutopayCheckout.Status.REFUNDED,
            ):
                # Dropped while this event was being confirmed (a newer tab, reconcile): never
                # granted, and its charge is refunded (once per payment id).
                return autopay.stray_event(checkout, event_type, payload)
            if checkout.status != AutopayCheckout.Status.AUTHENTICATED:
                return outcome
            if checkout.is_offer and event_type != "subscription.charged":
                return outcome
            if checkout.is_scheduled and event_type == "subscription.authenticated":
                return outcome
        elif checkout.status != AutopayCheckout.Status.AUTHENTICATED:
            # Abandoned or refunded: it must not charge. Cancel it and refund this charge.
            return autopay.stray_event(checkout, event_type, payload)
        if checkout.is_scheduled and checkout.applied_at is None:
            if event_type == "subscription.authenticated":
                return "duplicate"
            charged = event_type == "subscription.charged" and _captured(payload)
            paid = charged or not services.entity_unpaid(entity)
            first_charge = None
            can_start = checkout.starts_at <= timezone.now() + autopay.CHARGE_CLOCK_SKEW
            if paid and not charged and can_start:
                # Taking over on an activation: its first charge may have been taken early
                # (left for the start below) or its webhook lost. Network before the locks; a
                # failure raises and Razorpay retries the delivery.
                first_charge = autopay.change_first_charge(checkout)
            took_over = autopay.take_over(
                checkout.pk, paid=paid, entity=entity if paid else None, first_charge=first_charge
            )
            if not took_over and charged:
                # Captured before its start (more than the clock skew early): kept for the
                # change, which invoices it at its start; refunded if the change is dropped.
                # None: the change was dropped meanwhile, so the charge is refunded below.
                kept = autopay.keep_early_charge(checkout.pk, _entity(payload, "payment"))
                if kept is not None:
                    return kept
        if checkout.is_offer and event_type == "subscription.authenticated":
            return "duplicate"
        return None
    if checkout.is_scheduled and checkout.applied_at is None:
        if event_type in ("subscription.cancelled", "subscription.completed"):
            autopay.drop_change(checkout.pk)
            logger.warning(
                "Plan change %s of workspace %s ended at Razorpay before it started",
                checkout.razorpay_subscription_id,
                checkout.workspace_id,
            )
            return "processed"
        if event_type in ("subscription.pending", "subscription.halted") and (
            checkout.status == AutopayCheckout.Status.AUTHENTICATED
            and checkout.starts_at <= timezone.now()
        ):
            # Its start has come and its first charge failed: it becomes the workspace's
            # subscription with the short grace, and the usual handler records the failure.
            autopay.take_over(checkout.pk, paid=False)
            return None
        logger.info("Razorpay %s for a plan change that hasn't started ignored", event_type)
        return "ignored"
    return None


def _captured(payload: Mapping[str, Any]) -> bool:
    return _entity(payload, "payment").get("status") == "captured"


def _entity(payload: Mapping[str, Any], name: str) -> dict:
    container = payload.get("payload")
    item = container.get(name) if isinstance(container, dict) else None
    entity = item.get("entity") if isinstance(item, dict) else None
    return entity if isinstance(entity, dict) else {}


def _order_paid(payload: Mapping[str, Any]) -> str:
    """``order.paid`` for a one-time (prepaid) billing order: fulfil it once."""
    entity = _entity(payload, "order")
    order_id = entity.get("id")
    order = (
        BillingOrder.objects.filter(provider=BillingProvider.RAZORPAY, order_id=order_id).first()
        if isinstance(order_id, str) and order_id
        else None
    )
    if order is None:
        logger.info("Razorpay order.paid for an unknown order %r ignored", order_id)
        return "ignored"
    amount = entity.get("amount")
    if isinstance(amount, bool) or amount != order.amount_paise:
        logger.warning(
            "Razorpay order %s was paid %r paise, expected %s; ignored",
            order.order_id,
            amount,
            order.amount_paise,
        )
        return "ignored"
    payment = _entity(payload, "payment")
    payment_id = str(payment.get("id") or "")[:64] or order.order_id
    fulfilled = services.fulfil_order(
        order.order_id,
        payment_id=payment_id,
        paid_at=services.timestamp_to_datetime(payment.get("created_at")),
    )
    return "processed" if fulfilled else "duplicate"


def _activated(subscription: Subscription, entity: dict, payload: Mapping[str, Any]) -> None:
    """The first activation of a checkout (``activate`` refuses an entity with no paid cycle:
    an approved mandate isn't a payment). For a subscription that is already activated it
    changes nothing: neither a later period nor a retried plan is granted without the captured
    charge (``subscription.charged``), which may arrive before or after this event."""
    if subscription.activated_at is not None and not subscription.checkout_in_progress:
        logger.info(
            "subscription.activated for activated %s: waiting for the charge", subscription.pk
        )
        return
    services.activate(subscription, entity)


def _charged(subscription: Subscription, entity: dict, payload: Mapping[str, Any]) -> None:
    """A charge: only a captured payment with an id grants or extends anything. The add-on
    payment of the first-month offer (already granted and invoiced at confirm) never moves the
    offer month or its invoice."""
    payment = _entity(payload, "payment")
    status = payment.get("status")
    raw_id = payment.get("id")
    if status != "captured" or not isinstance(raw_id, str) or not raw_id:
        logger.warning(
            "subscription.charged for %s with a %r payment %r; nothing applied",
            subscription.pk,
            status,
            raw_id,
        )
        return
    offer_checkout = AutopayCheckout.objects.filter(
        razorpay_subscription_id=subscription.razorpay_subscription_id,
        first_payment_id=raw_id[:64],
        discount_percent__isnull=False,
    ).first()
    if offer_checkout is not None:
        logger.info("subscription.charged for the offer's add-on payment %s ignored", raw_id)
        return
    # Razorpay's clock (seconds), like the failure events it is compared with.
    charged_at = (
        services.timestamp_to_datetime(payment.get("created_at"))
        or services.timestamp_to_datetime(payload.get("created_at"))
        or timezone.now()
    )
    if subscription.ended_by_admin_at is not None and subscription.status in (
        Status.CANCELLED,
        Status.EXPIRED,
        Status.HALTED,
    ):
        # Ended by hand: a charge that still reaches us is returned, never a restored plan.
        from . import autopay

        logger.error(
            "Charge %s for %s after its access was ended in admin: refunding",
            raw_id,
            subscription.pk,
        )
        autopay.record_stray_payment(
            raw_id[:64],
            razorpay_subscription_id=subscription.razorpay_subscription_id or "",
            workspace_id=subscription.workspace_id,
            reason="ended_by_admin",
        )
        transaction.on_commit(
            partial(autopay.cancel_at_razorpay, subscription.razorpay_subscription_id)
        )
        return
    if _charge_overlaps_change(subscription, raw_id[:64], entity, payment):
        # Cancelled at its period end, with an approved plan change that starts then: a new
        # charge on the old subscription would pay twice for the same time. Refunded, and
        # the old mandate cancelled now; the paid period runs on, then the change starts.
        from . import autopay

        logger.error(
            "Charge %s on %s while a plan change waits: refunding", raw_id, subscription.pk
        )
        autopay.record_stray_payment(
            raw_id[:64],
            razorpay_subscription_id=subscription.razorpay_subscription_id or "",
            workspace_id=subscription.workspace_id,
            reason="change_pending",
        )
        transaction.on_commit(
            partial(autopay.cancel_at_razorpay, subscription.razorpay_subscription_id)
        )
        return
    has_period = entity.get("current_start") and entity.get("current_end")
    # The confirm step (or the safety net) may have recorded this payment with our estimate of
    # its period, before Razorpay's dates were known: Razorpay's dates for the same payment
    # replace it, even a shorter month, so the period stays covered by its invoice. A period
    # that another payment bought is never shortened.
    own_period = bool(has_period) and _period_bought_by(subscription, raw_id[:64])
    if not services.activate(subscription, entity, paid=True, own_period=own_period):
        # Cancelled or expired before this delayed charge was processed: the customer paid for
        # Razorpay's period, so it runs to its end and doesn't renew.
        paid_until = services.timestamp_to_datetime(entity.get("current_end"))
        if paid_until is not None and paid_until > timezone.now():
            logger.warning(
                "Late charge for ended %s; access restored until %s", subscription.pk, paid_until
            )
            transitions.grant_paid_period(
                subscription,
                now=timezone.now(),
                period_start=services.timestamp_to_datetime(entity.get("current_start")),
                period_end=paid_until,
                cancel_at_period_end=True,
            )
            subscription.save()
    transitions.record_charge(subscription, charged_at)
    subscription.save(update_fields=["last_charged_at", "updated_at"])
    payment_id = payment.get("id")
    if not isinstance(payment_id, str) or not payment_id:
        logger.warning("subscription.charged for %s without a payment id", subscription.pk)
        return
    issued_at = timezone.now()
    period_start = (
        services.timestamp_to_datetime(entity.get("current_start"))
        or subscription.current_period_start
        or issued_at
    )
    period_end = (
        services.timestamp_to_datetime(entity.get("current_end"))
        or subscription.current_period_end
        or services.period_end_after(period_start, subscription.interval)
    )
    amount = payment.get("amount")
    invoice, created = services.create_paid_invoice(
        subscription=subscription,
        payment_id=payment_id[:64],
        issued_at=issued_at,
        period_start=period_start,
        period_end=period_end,
        razorpay_invoice_id=str(payment.get("invoice_id") or "")[:64],
        amount_paid_paise=amount
        if isinstance(amount, int) and not isinstance(amount, bool)
        else None,
    )
    # The confirm step may have invoiced this payment before Razorpay's period was known.
    if (
        not created
        and has_period
        and invoice.subscription_id == subscription.pk
        and (invoice.period_start, invoice.period_end) != (period_start, period_end)
    ):
        invoice.period_start, invoice.period_end = period_start, period_end
        invoice.save(update_fields=["period_start", "period_end", "updated_at"])


def _charge_overlaps_change(
    subscription: Subscription, payment_id: str, entity: dict, payment: dict
) -> bool:
    """A new captured charge (not invoiced yet) for a cycle after the running period (its
    ``current_start``, else the payment's time, no earlier than the period end, within
    ``CYCLE_TOLERANCE``) on an active plan cancelled at its period end whose approved plan
    change replaces it at that end. A charge for the running period itself (e.g. a delayed
    ``charged`` for the payment that bought it) goes the usual way."""
    from . import autopay

    if subscription.status != Status.ACTIVE or not subscription.cancel_at_period_end:
        return False
    period_end = subscription.current_period_end
    cycle_start = services.timestamp_to_datetime(entity.get("current_start"))
    if cycle_start is None:
        cycle_start = services.timestamp_to_datetime(payment.get("created_at"))
    if period_end is None or cycle_start is None:
        return False
    if cycle_start < period_end - autopay.CYCLE_TOLERANCE:
        return False
    change = autopay.pending_change(subscription.workspace)
    if change is None:
        return False
    if change.replaces_razorpay_subscription_id != subscription.razorpay_subscription_id:
        return False
    return not Invoice.objects.filter(payment_id=payment_id).exists()


def _period_bought_by(subscription: Subscription, payment_id: str) -> bool:
    """The running period is exactly the one invoiced for ``payment_id``: that payment bought
    it (an active plan only)."""
    if subscription.status != Status.ACTIVE or subscription.current_period_end is None:
        return False
    invoice = Invoice.objects.filter(subscription=subscription, payment_id=payment_id).first()
    if invoice is None:
        return False
    period = (subscription.current_period_start, subscription.current_period_end)
    return (invoice.period_start, invoice.period_end) == period


def _set_status(status: str) -> Handler:
    """``subscription.pending`` (a charge failed, Razorpay retries) and ``halted`` (retries
    over). Only an activated subscription changes: a checkout in progress, a workspace awaiting
    payment, a plan that ended or a cancelled plan whose period is paid never do. ``pending``
    starts the fixed grace once (:func:`transitions.start_payment_grace`); it never restores a
    halted plan (only a captured charge does). The period isn't moved: it is the paid one."""

    def handler(subscription: Subscription, entity: dict, payload: Mapping[str, Any]) -> None:
        now = timezone.now()
        failed_at = services.timestamp_to_datetime(payload.get("created_at")) or now
        if subscription.status in (Status.CANCELLED, Status.EXPIRED, Status.AWAITING_PAYMENT):
            logger.info(
                "Ignoring %s for %s subscription %s", status, subscription.status, subscription.pk
            )
            return
        if subscription.checkout_in_progress:
            logger.info("Ignoring %s for the open checkout of %s", status, subscription.pk)
            return
        if subscription.last_charged_at is not None and failed_at <= subscription.last_charged_at:
            # A failure from before the latest captured charge (a redelivered webhook).
            logger.info("Ignoring a stale %s for %s", status, subscription.pk)
            return
        if (
            subscription.current_period_end is not None
            and subscription.current_period_end > now
            and services.period_paid(subscription)
        ):
            # The running period is paid: a failure can only be about a later charge, and
            # the safety net or the next failure after the period end handles that.
            logger.info("Ignoring %s for paid-up %s", status, subscription.pk)
            return
        if status == Status.PENDING:
            if not transitions.start_payment_grace(subscription, now=now, failed_at=failed_at):
                logger.info("Ignoring pending for %s %s", subscription.status, subscription.pk)
                return
        else:
            transitions.end_access(subscription, Status.HALTED)
        subscription.save()

    return handler


def _ended(subscription: Subscription, entity: dict, payload: Mapping[str, Any]) -> None:
    """``subscription.cancelled``/``completed``. An auto-pay plan whose current period is paid
    keeps its access until that period ends, whoever cancelled (the owner at period end, the
    first-month offer cancelled at Razorpay at once, a bank revoking the mandate, or a webhook
    processed before our own cancel was saved); so does a plan with an approved change, until
    the change starts. ``autopay.end_cancelled_autopay`` finishes both. A workspace awaiting
    payment never changes here; an open checkout is forgotten."""
    from . import autopay

    now = timezone.now()
    if subscription.checkout_in_progress:
        transitions.forget_checkout(subscription, keep_trial=True, now=now)
        subscription.cancel_at_period_end = False
        subscription.save()
        return
    if subscription.status in (Status.AWAITING_PAYMENT, Status.CANCELLED, Status.EXPIRED):
        logger.info("Ignoring the end of %s: it is %s", subscription.pk, subscription.status)
        return
    # Razorpay's end date may shorten our period, never lengthen it (that would be unpaid).
    razorpay_end = services.timestamp_to_datetime(entity.get("current_end"))
    if razorpay_end is not None and (
        subscription.current_period_end is None or razorpay_end < subscription.current_period_end
    ):
        subscription.current_period_end = razorpay_end
    period_end = subscription.current_period_end
    # Kept only with a captured payment for the current period (its invoice), never on dates
    # alone: an unpaid period (e.g. a plan change whose first charge failed) ends here.
    paid_ahead = (
        subscription.status == Status.ACTIVE
        and not subscription.is_prepaid
        and subscription.activated_at is not None
        and period_end is not None
        and period_end > now
        and services.period_paid(subscription)
    )
    # A plan change takes over at the old period's end (the hourly task, or its first charge).
    change_due_soon = (
        period_end is not None
        and period_end > now - timedelta(hours=2)
        and services.period_paid(subscription)
        and autopay.pending_change(subscription.workspace) is not None
    )
    if subscription.status == Status.ACTIVE and (paid_ahead or change_due_soon):
        logger.info(
            "Razorpay ended %s; workspace %s keeps its plan until %s",
            subscription.razorpay_subscription_id,
            subscription.workspace_id,
            period_end,
        )
        transitions.keep_until_period_end(subscription)
        subscription.save()
        return
    ended = period_end is None or period_end <= now
    transitions.end_access(subscription, Status.EXPIRED if ended else Status.CANCELLED)
    subscription.save()


# --- Cashfree (prepaid orders) --------------------------------------------------------------

CASHFREE_SUCCESS = "PAYMENT_SUCCESS_WEBHOOK"
CASHFREE_LOGGED = frozenset({"PAYMENT_FAILED_WEBHOOK", "PAYMENT_USER_DROPPED_WEBHOOK"})


def handle_cashfree_event(payload: Mapping[str, Any]) -> str:
    """Apply one signed Cashfree payment webhook. Returns ``processed``, ``duplicate``,
    ``logged`` or ``ignored``. Raising makes the view answer 500 and Cashfree retry."""
    event_type = payload.get("type")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    order = data.get("order") if isinstance(data.get("order"), dict) else {}
    payment = data.get("payment") if isinstance(data.get("payment"), dict) else {}
    order_id = order.get("order_id")
    if event_type in CASHFREE_LOGGED:
        logger.info(
            "Cashfree %s for order %s (payment status %s)",
            event_type,
            order_id,
            payment.get("payment_status"),
        )
        return "logged"
    if event_type != CASHFREE_SUCCESS or payment.get("payment_status") != "SUCCESS":
        logger.info("Cashfree event %r not handled", event_type)
        return "ignored"

    billing_order = (
        BillingOrder.objects.filter(order_id=order_id).first()
        if isinstance(order_id, str) and order_id
        else None
    )
    if billing_order is None:
        logger.info("Cashfree payment for an unknown order %r ignored", order_id)
        return "ignored"
    amount = services.rupees_to_paise(order.get("order_amount"))
    if amount != billing_order.amount_paise:
        logger.warning(
            "Cashfree payment for order %s was %s paise, expected %s; ignored",
            order_id,
            amount,
            billing_order.amount_paise,
        )
        return "ignored"
    payment_id = str(payment.get("cf_payment_id") or "")[:64] or billing_order.order_id
    fulfilled = services.fulfil_order(
        billing_order.order_id, payment_id=payment_id, paid_at=_parse_time(payment)
    )
    return "processed" if fulfilled else "duplicate"


def _parse_time(payment: Mapping[str, Any]) -> datetime | None:
    value = payment.get("payment_time")
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=INDIA_TZ)


SUBSCRIPTION_HANDLERS: dict[str, Handler] = {
    "subscription.authenticated": _activated,
    "subscription.activated": _activated,
    "subscription.charged": _charged,
    "subscription.pending": _set_status(Status.PENDING),
    "subscription.halted": _set_status(Status.HALTED),
    "subscription.cancelled": _ended,
    "subscription.completed": _ended,
}
