import { useState } from 'react'
import { Link } from 'react-router'
import { Button, buttonClasses, Skeleton, Spinner, StatusBadge } from '../../../components/app'
import { site } from '../../../config/site'
import { formatDate } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { actionErrorMessage } from '../settings/ui/hooks'
import { Notice } from '../settings/ui/Notice'
import { SectionCard } from '../settings/ui/SectionCard'
import { CancelSubscriptionDialog } from './CancelSubscriptionDialog'
import { formatPaise, formatPlanPrice, gstSuffix } from './money'
import { daysUntil, intervalLabels, isFutureDate, isRetiredPlan, planPricePaise, type Subscription } from './plans'
import { useInvoices, usePlans, useSubscription } from './queries'
import { trialHeadline } from './sendGate'
import { isAwaitingPayment, offerMonthOf, trialUnavailableText } from './trial'
import { StartTrialButton } from './TrialGate'
import { providerNames } from './useCheckout'

/** A prepaid plan shows a renewal notice this many days before it ends. */
const RENEWAL_NOTICE_DAYS = 7

export function SubscriptionCard() {
  const subscription = useSubscription()

  if (subscription.isPending) {
    return (
      <SectionCard id="billing-subscription" title="Current plan">
        <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading your plan">
          <Skeleton className="h-6 w-40" />
          <Skeleton className="h-4 w-64" />
        </div>
      </SectionCard>
    )
  }

  if (subscription.isError) {
    return (
      <Notice
        tone="danger"
        role="alert"
        title="Couldn't load your plan"
        action={
          <Button variant="secondary" size="sm" onClick={() => void subscription.refetch()}>
            Try again
          </Button>
        }
      >
        {actionErrorMessage(subscription.error)}
      </Notice>
    )
  }

  return <SubscriptionDetails subscription={subscription.data} />
}

function SubscriptionDetails({ subscription }: { subscription: Subscription }) {
  const { workspaceId, timeZone, can } = useWorkspace()
  const isOwner = can('owner')
  const [cancelOpen, setCancelOpen] = useState(false)
  const { plan, status, interval } = subscription
  const trialDays = daysUntil(subscription.trial_ends_at)
  const periodEnd = formatDate(subscription.current_period_end, timeZone)
  const canCancel = isOwner && (status === 'active' || status === 'halted') && !subscription.cancel_at_period_end
  const isPaid = status === 'active' || status === 'halted' || (status === 'cancelled' && isFutureDate(subscription.current_period_end))
  // A one-time (prepaid) plan isn't charged again; it is continued by choosing a plan with auto-pay.
  const prepaid = subscription.payment_mode === 'one_time'
  const autopay = subscription.payment_mode === 'autopay'
  const providerName = providerNames[subscription.provider ?? subscription.checkout_provider ?? 'razorpay']
  const paymentsLabel = prepaid ? `${providerName}, paid once` : autopay ? `${providerName}, auto-pay` : providerName
  // A retired plan (Starter, Growth, Pro) keeps working but can't be bought again.
  const plans = usePlans()
  const retired = plans.data ? isRetiredPlan(plan, plans.data) : false
  // Null when the plan's interval can't be bought right now (no Razorpay plan, or Razorpay unreachable).
  const planPrice = planPricePaise(plan, interval)
  const daysLeft = prepaid && status === 'active' && !subscription.cancel_at_period_end ? daysUntil(subscription.current_period_end) : null
  // The discounted first month shows what was paid; invoices are readable by admins and owners.
  const invoices = useInvoices({ enabled: can('admin') && Boolean(subscription.trial_offer?.offer_used) })
  const offerMonth = offerMonthOf(subscription, invoices.items)
  const awaiting = isAwaitingPayment(subscription)
  const paidTrial = status === 'trialing' && Boolean(subscription.trial_offer?.purchased)
  const offer = subscription.trial_offer?.offer ?? null
  const nextCharge = subscription.next_charge

  return (
    <SectionCard
      id="billing-subscription"
      title="Current plan"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={status} />
          {subscription.cancel_at_period_end && status === 'active' && <StatusBadge tone="amber">Cancels {periodEnd}</StatusBadge>}
        </div>
      }
      footer={
        isOwner ? (
          <>
            {canCancel && (
              <Button variant="ghost" onClick={() => setCancelOpen(true)}>
                {prepaid ? 'Cancel plan' : 'Cancel subscription'}
              </Button>
            )}
            <Link
              to={`/app/w/${workspaceId}/billing/plans?interval=${interval}`}
              className={buttonClasses(status === 'active' || awaiting ? 'secondary' : 'primary', 'md')}
            >
              {status === 'active' ? 'Change plan' : 'Choose a plan'}
            </Link>
            {awaiting && <StartTrialButton />}
          </>
        ) : (
          <p className="text-[13px] text-muted">Only the workspace owner can change the plan or cancel.</p>
        )
      }
    >
      <div className="flex flex-col gap-4">
        <div>
          <p className="font-display text-xl font-semibold tracking-[-0.01em] text-ink">{awaiting ? 'No plan yet' : plan.name}</p>
          <p className="text-sm text-muted">
            {awaiting
              ? 'Your trial hasn’t started'
              : status === 'trialing'
                ? paidTrial
                  ? `Paid trial of the ${plan.name} plan`
                  : `Trial of the ${plan.name} plan`
                : planPrice === null
                  ? `Billed ${interval === 'annual' ? 'yearly' : 'monthly'}`
                  : `${formatPlanPrice(planPrice)} / ${interval === 'annual' ? 'year' : 'month'}${gstSuffix(subscription.gst_rate_percent)}`}
          </p>
        </div>

        {retired && (
          <p className="text-sm text-ink-2">
            The {plan.name} plan is no longer offered. It keeps working as it is; to renew, choose one of the current plans.
          </p>
        )}

        {awaiting && (
          <Notice tone="warning" title={subscription.trial_offer?.can_buy_trial ? trialHeadline(subscription) : 'Choose a plan to start'}>
            Until then you can look around and connect your WhatsApp number, but nothing can be sent and the store is off.
            {subscription.trial_offer?.can_buy_trial && ' The trial is paid once; nothing is charged automatically after it.'}
            {isOwner ? ` ${trialUnavailableText(subscription.trial_offer) ?? ''}` : ' Ask the workspace owner to start the trial.'}
          </Notice>
        )}

        {status === 'trialing' && trialDays !== null && (
          <Notice
            tone={trialDays <= 3 ? 'warning' : 'info'}
            title={trialDays === 0 ? 'Your trial ends today' : `${trialDays} ${trialDays === 1 ? 'day' : 'days'} left in your trial`}
          >
            The trial ends on {formatDate(subscription.trial_ends_at, timeZone)}.{' '}
            {paidTrial && 'Nothing is charged automatically when it ends. '}Choose a plan before then to keep using {site.name} without a
            break.
          </Notice>
        )}
        {offer && status !== 'active' && (
          <Notice tone="success" title={`Your first month is ${offer.discount_percent}% off`}>
            Choose a monthly plan by {formatDate(offer.ends_at, timeZone)} to pay {offer.discount_percent}% less for your first month. From
            the second month, the normal price is charged by auto-pay until you cancel.
          </Notice>
        )}
        {status === 'pending' && (
          <div role="status" className="flex items-start gap-3 rounded-lg border border-line bg-paper px-4 py-3 text-sm">
            <Spinner size="sm" label="Confirming payment" />
            <div>
              <p className="font-medium text-ink">Confirming your payment…</p>
              <p className="text-[13px] text-muted">
                {providerName} is confirming the payment. This usually takes under a minute and this page updates on its own.
              </p>
            </div>
          </div>
        )}
        {offerMonth && (
          <p className="text-sm text-ink-2">
            First month paid at {offerMonth.percent}% off: {formatPaise(offerMonth.paidPaise)}.
          </p>
        )}
        {status === 'active' &&
          (prepaid ? (
            <p className="text-sm text-ink-2">
              {subscription.cancel_at_period_end
                ? `Your plan ends on ${periodEnd}. You keep access until then.`
                : `Paid until ${periodEnd}. Nothing is charged automatically; choose a plan with auto-pay before then to keep it going.`}
            </p>
          ) : (
            <p className="text-sm text-ink-2">
              {subscription.cancel_at_period_end
                ? `Your subscription ends on ${periodEnd}. You keep access until then and won't be charged again.`
                : nextCharge
                  ? `Renews automatically on ${formatDate(nextCharge.at, timeZone)}. Next charge: ${formatPaise(nextCharge.amount_paise)} by auto-pay.`
                  : `Renews automatically on ${periodEnd}.`}
            </p>
          ))}
        {status === 'active' && subscription.cancel_at_period_end && nextCharge && (
          <p className="text-sm text-ink-2">
            Your next plan starts on {formatDate(nextCharge.at, timeZone)}: {formatPaise(nextCharge.amount_paise)} by auto-pay.
          </p>
        )}
        {daysLeft !== null && daysLeft <= RENEWAL_NOTICE_DAYS && (
          <Notice
            tone={daysLeft <= 1 ? 'warning' : 'info'}
            title={daysLeft === 0 ? 'Your plan ends today' : `Your plan ends in ${daysLeft} ${daysLeft === 1 ? 'day' : 'days'}`}
          >
            Choose a plan with auto-pay before {periodEnd} to keep using {site.name} without a break.
            {!isOwner && ' Ask the workspace owner to choose a plan.'}
          </Notice>
        )}
        {status === 'halted' && (
          <Notice tone="danger" title="Razorpay couldn't collect your last payment">
            Razorpay may retry the charge. Check the payment method on your mandate, or choose a plan again to pay now. Contact{' '}
            {site.email.support} if you need help.
          </Notice>
        )}
        {status === 'cancelled' && (
          <Notice tone="warning" title="Subscription cancelled">
            {isFutureDate(subscription.current_period_end)
              ? `You keep access until ${periodEnd}. Choose a plan to subscribe again.`
              : 'Choose a plan to subscribe again.'}
          </Notice>
        )}
        {status === 'expired' && (
          <Notice tone="warning" title={subscription.trial_ends_at && !subscription.current_period_end ? 'Your trial has ended' : 'Your plan has expired'}>
            Choose a plan to continue using {site.name}.
          </Notice>
        )}

        {isPaid && (
          <dl className="grid gap-x-6 gap-y-2 border-t border-line-2 pt-4 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-[12.5px] text-muted">Billing cycle</dt>
              <dd className="text-ink">{intervalLabels[interval]}</dd>
            </div>
            <div>
              <dt className="text-[12.5px] text-muted">Current period</dt>
              <dd className="text-ink">
                {formatDate(subscription.current_period_start, timeZone)} – {periodEnd}
              </dd>
            </div>
            <div>
              <dt className="text-[12.5px] text-muted">Payments</dt>
              <dd className="text-ink">{paymentsLabel}</dd>
            </div>
          </dl>
        )}
      </div>

      {cancelOpen && <CancelSubscriptionDialog subscription={subscription} offerMonth={offerMonth} onClose={() => setCancelOpen(false)} />}
    </SectionCard>
  )
}
