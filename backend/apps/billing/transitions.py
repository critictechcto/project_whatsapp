"""Every change of ``Subscription.status`` goes through these helpers
(docs/contracts/billing-paid-trial.md, "State machine").

The rules they keep:

- **Access needs money.** Only :func:`grant_paid_period` (a captured payment, a paid order, or a
  paid trial through :func:`start_trial`) makes a workspace ``active``; it always clears
  ``payment_grace_ends_at``.
- **A grace is short, fixed and only for a paying customer.** :func:`start_payment_grace` moves
  an *activated* subscription (never a checkout in progress) to ``pending`` with a deadline
  that is set once and never extended; the hourly task ends it with :func:`end_access`.
- **Ending clears what kept access.** :func:`end_access` sets ``halted``/``cancelled``/
  ``expired``, clears ``cancel_at_period_end`` and the grace, and records ``access_ended_at``
  (kept when a plan starts again, so messages queued before it are never sent).
- **A checkout never grants anything.** :func:`start_checkout` records the open Razorpay
  subscription (a trial shows ``pending``, which a trial is entitled to anyway);
  :func:`forget_checkout` drops it again.

Helpers change the instance and don't save, unless their name says otherwise (``*_rows``)."""

from datetime import datetime, timedelta

from django.db.models import Case, F, Value, When
from django.utils import timezone

from .models import BillingProvider, Plan, Subscription

Status = Subscription.Status
ENDED = (Status.HALTED, Status.CANCELLED, Status.EXPIRED)
# How long access lasts while Razorpay retries a failed charge (T+1..T+3) or a plan change's
# first charge is awaited; a day more than Razorpay's retries, so a late success isn't cut off.
PAYMENT_GRACE = timedelta(days=4)
_KEEP = object()


def grant_paid_period(
    subscription: Subscription,
    *,
    now: datetime,
    plan: Plan | None = None,
    interval: str | None = None,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    provider: str = BillingProvider.RAZORPAY,
    prepaid: bool = False,
    razorpay_subscription_id=_KEEP,
    customer_id: str | None = None,
    cancel_at_period_end: bool | None = None,
    charged_at: datetime | None = None,
) -> None:
    """``active``: a captured payment (or a paid order) covers the period. Clears the grace,
    the open checkout and the trial end. Only the period bounds given are changed.
    ``charged_at`` records when the captured charge was taken (see :func:`record_charge`)."""
    if plan is not None:
        subscription.plan = plan
    if interval is not None:
        subscription.interval = interval
    note_unrecorded_end(subscription, now)
    subscription.status = Status.ACTIVE
    subscription.provider = provider
    subscription.prepaid = prepaid
    subscription.activated_at = subscription.activated_at or now
    subscription.checkout_plan = None
    subscription.checkout_interval = ""
    subscription.payment_grace_ends_at = None
    subscription.trial_ends_at = None
    subscription.ended_by_admin_at = None
    if charged_at is not None:
        record_charge(subscription, charged_at)
    if razorpay_subscription_id is not _KEEP:
        if razorpay_subscription_id != subscription.razorpay_subscription_id:
            subscription.razorpay_cancelled_at = None
        subscription.razorpay_subscription_id = razorpay_subscription_id
    if period_start is not None:
        subscription.current_period_start = period_start
    if period_end is not None:
        subscription.current_period_end = period_end
    if customer_id:
        subscription.razorpay_customer_id = customer_id[:64]
    if cancel_at_period_end is not None:
        subscription.cancel_at_period_end = cancel_at_period_end


def note_unrecorded_end(subscription: Subscription, now: datetime) -> None:
    """Access starts again on a row that ended without ``access_ended_at`` (ended before it
    existed, e.g. by older code during a rolling deploy): record ``now``, the latest moment it
    can have ended, so messages queued before it are still never sent."""
    if subscription.status in ENDED and subscription.access_ended_at is None:
        subscription.access_ended_at = now


def record_charge(subscription: Subscription, charged_at: datetime) -> None:
    """Remember the latest captured charge: failure events created before it are stale."""
    if subscription.last_charged_at is None or charged_at > subscription.last_charged_at:
        subscription.last_charged_at = charged_at


def start_trial(
    subscription: Subscription, *, plan: Plan, started_at: datetime, ends_at: datetime
) -> None:
    """``trialing``: a paid trial (the trial order is paid)."""
    note_unrecorded_end(subscription, started_at)
    subscription.plan = plan
    subscription.interval = Subscription.Interval.MONTHLY
    subscription.status = Status.TRIALING
    subscription.trial_ends_at = ends_at
    subscription.current_period_start = started_at
    subscription.current_period_end = None
    subscription.cancel_at_period_end = False
    subscription.payment_grace_ends_at = None


def can_start_payment_grace(subscription: Subscription) -> bool:
    """Only a subscription Razorpay activated (a paying customer), never a checkout."""
    return (
        subscription.activated_at is not None
        and not subscription.checkout_in_progress
        and subscription.status in (Status.ACTIVE, Status.PENDING)
    )


def grace_deadline(subscription: Subscription, failed_at: datetime) -> datetime:
    """``PAYMENT_GRACE`` from the later of the paid period's end and the failure: never from
    the moment a late webhook happens to be processed."""
    period_end = subscription.current_period_end
    start = max(period_end, failed_at) if period_end is not None else failed_at
    return start + PAYMENT_GRACE


def start_payment_grace(
    subscription: Subscription,
    *,
    now: datetime,
    failed_at: datetime | None = None,
    deadline: datetime | None = None,
) -> bool:
    """``pending`` until a fixed deadline while a charge is retried: ``deadline``, else
    :func:`grace_deadline` from ``failed_at`` (or ``now``). Set once per retry: while
    ``pending`` a deadline is never moved; a deadline left on an ``active`` row (older code
    didn't clear it) belongs to an earlier retry and is replaced. Returns False (and changes
    nothing) for a subscription that may not have one."""
    if not can_start_payment_grace(subscription):
        return False
    if subscription.status == Status.ACTIVE:
        subscription.payment_grace_ends_at = None
    subscription.status = Status.PENDING
    if subscription.payment_grace_ends_at is None:
        subscription.payment_grace_ends_at = deadline or grace_deadline(
            subscription, failed_at or now
        )
    return True


def end_access(subscription: Subscription, status: str, *, now: datetime | None = None) -> None:
    """``halted`` (payment failed), ``cancelled`` or ``expired``: no plan features and nothing
    can be sent (billing-paid-trial.md, "When access ends"). ``access_ended_at`` is the moment
    access ended: set when the row stops being entitled, kept when an ended row only moves from
    one ended status to another (e.g. ``halted`` to ``cancelled``)."""
    if status not in ENDED:
        raise ValueError(f"end_access needs one of {ENDED}, not {status!r}.")
    if subscription.status not in ENDED or subscription.access_ended_at is None:
        subscription.access_ended_at = now or timezone.now()
    subscription.status = status
    subscription.cancel_at_period_end = False
    subscription.payment_grace_ends_at = None


def end_access_by_admin(subscription: Subscription, *, now: datetime) -> None:
    """:func:`end_access` (``cancelled``) by hand: remembered, so a later charge is refunded
    instead of restoring the plan. The caller cancels at Razorpay."""
    end_access(subscription, Status.CANCELLED, now=now)
    subscription.ended_by_admin_at = now


def end_access_rows(queryset, status: str, *, now: datetime | None = None) -> int:
    """:func:`end_access` for many rows at once (scheduled tasks). In SQL the ``CASE`` reads
    each row's values from before this update, like :func:`end_access` reads the instance."""
    if status not in ENDED:
        raise ValueError(f"end_access needs one of {ENDED}, not {status!r}.")
    now = now or timezone.now()
    return queryset.update(
        status=status,
        cancel_at_period_end=False,
        payment_grace_ends_at=None,
        access_ended_at=Case(
            When(status__in=ENDED, access_ended_at__isnull=False, then=F("access_ended_at")),
            default=Value(now),
        ),
        updated_at=now,
    )


def keep_until_period_end(subscription: Subscription) -> None:
    """Stays ``active`` (paid) and ends at its period end."""
    subscription.cancel_at_period_end = True


def keeps_live_subscription(subscription: Subscription) -> bool:
    """A Razorpay subscription that is still retrying a failed charge (an activated plan in
    its grace) stays the workspace's until a new checkout is paid: a checkout must not cancel
    the mandate that may still pay."""
    return (
        subscription.status == Status.PENDING
        and subscription.activated_at is not None
        and bool(subscription.razorpay_subscription_id)
        and subscription.payment_grace_ends_at is not None
    )


def start_checkout(
    subscription: Subscription, *, razorpay_subscription_id: str, plan: Plan, interval: str
) -> str | None:
    """Record an open checkout; returns the Razorpay subscription it replaces (to cancel). A
    trial shows ``pending``; nothing else changes status (awaiting payment, a failed renewal's
    grace and an ended plan stay as they are)."""
    superseded = None
    if subscription.razorpay_subscription_id != razorpay_subscription_id:
        superseded = subscription.razorpay_subscription_id
        subscription.razorpay_subscription_id = razorpay_subscription_id
        subscription.activated_at = None
    subscription.checkout_plan = plan
    subscription.checkout_interval = interval
    if subscription.status == Status.TRIALING:
        subscription.status = Status.PENDING
    return superseded


def forget_checkout(subscription: Subscription, *, keep_trial: bool, now: datetime) -> None:
    """Forget an unactivated Razorpay subscription.

    During a trial the workspace returns to ``trialing`` when ``keep_trial`` (``expired`` if the
    trial is over), otherwise it is ``cancelled``. A failed renewal keeps its grace; a halted
    workspace becomes ``cancelled``; one awaiting payment stays so."""
    subscription.razorpay_subscription_id = None
    subscription.checkout_plan = None
    subscription.checkout_interval = ""
    if subscription.status == Status.PENDING and subscription.payment_grace_ends_at:
        return
    if subscription.status in (Status.TRIALING, Status.PENDING):
        if not keep_trial:
            end_access(subscription, Status.CANCELLED)
        elif subscription.trial_ends_at and subscription.trial_ends_at > now:
            subscription.status = Status.TRIALING
        else:
            end_access(subscription, Status.EXPIRED)
    elif subscription.status == Status.HALTED:
        end_access(subscription, Status.CANCELLED)


def apply_change(
    subscription: Subscription,
    *,
    razorpay_subscription_id: str,
    plan: Plan,
    interval: str,
    starts_at: datetime,
    paid: bool,
    period_end: datetime,
    now: datetime,
) -> None:
    """A plan change takes over at ``starts_at``: ``active`` for its period when its first
    charge is captured, otherwise ``pending`` with the grace from ``starts_at``."""
    subscription.razorpay_subscription_id = razorpay_subscription_id
    subscription.cancel_at_period_end = False
    if paid:
        grant_paid_period(
            subscription,
            now=now,
            plan=plan,
            interval=interval,
            period_start=starts_at,
            period_end=period_end,
        )
        return
    grace_end = starts_at + PAYMENT_GRACE
    note_unrecorded_end(subscription, now)
    subscription.plan = plan
    subscription.interval = interval
    subscription.provider = BillingProvider.RAZORPAY
    subscription.prepaid = False
    subscription.activated_at = subscription.activated_at or now
    subscription.checkout_plan = None
    subscription.checkout_interval = ""
    subscription.status = Status.PENDING
    subscription.payment_grace_ends_at = grace_end
    subscription.current_period_start = starts_at
    subscription.current_period_end = grace_end
