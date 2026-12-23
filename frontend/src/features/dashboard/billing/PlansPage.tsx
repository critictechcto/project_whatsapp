import { ArrowLeft, Check } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { Button, buttonClasses, PageHeader, Skeleton, Spinner, StatusBadge } from '../../../components/app'
import { site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { formatDate } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { useOnboarding } from '../onboarding/api'
import { goalLabel } from '../onboarding/goalSteps'
import { actionErrorMessage } from '../settings/ui/hooks'
import { Notice } from '../settings/ui/Notice'
import { SegmentedControl } from '../settings/ui/SegmentedControl'
import { CheckoutTermsDialog } from './CheckoutTermsDialog'
import { formatPlanPrice, gstRateOf } from './money'
import {
  annualSavingLabel,
  featureLabels,
  hasNoPaidPlan,
  intervalLabels,
  isFutureDate,
  isRetiredPlan,
  limitLabel,
  planCopy,
  planPricePaise,
  RECOMMENDED_PLAN_ID,
  suggestedPlanId,
  type BillingInterval,
  type Plan,
} from './plans'
import { usePlans, usePublicPlans, useSubscription } from './queries'
import { isAwaitingPayment, type FirstMonthOffer } from './trial'
import { trialHeadline } from './sendGate'
import { StartTrialButton } from './TrialGate'
import { checkoutStageText, useCheckout } from './useCheckout'

const limitKeys = ['whatsapp_numbers', 'members', 'contacts'] as const

export function PlansPage() {
  const { workspaceId, timeZone, can } = useWorkspace()
  const isOwner = can('owner')
  const [params] = useSearchParams()
  const [interval, setBillingInterval] = useState<BillingInterval>(params.get('interval') === 'annual' ? 'annual' : 'monthly')
  const plans = usePlans()
  const subscription = useSubscription()
  const onboarding = useOnboarding()
  const publicPlans = usePublicPlans()
  const { checkout, confirm, cancel, stage, planId, provider, review, payError } = useCheckout()
  const resumePlan = params.get('resume') === '1' ? plans.data?.find((plan) => plan.id === params.get('plan')) : undefined

  const current = subscription.data
  const active = current?.status === 'active'
  const periodEnd = formatDate(current?.current_period_end, timeZone)
  // Razorpay can't change an auto-pay subscription in place: the owner cancels first, then the new plan starts when the old one ends.
  const mustCancelFirst = active && current?.payment_mode === 'autopay' && !current.cancel_at_period_end
  // A paid period that runs on (cancelled auto-pay, or a prepaid plan): a plan chosen now starts when it ends.
  const startsLater = active && isFutureDate(current?.current_period_end) && (current?.cancel_at_period_end || current?.payment_mode === 'one_time')
  // `pending` without a provider is a trial whose auto-pay checkout was abandoned: nothing is paid, so the plan stays choosable.
  const isCurrent = (plan: Plan) =>
    current?.plan.id === plan.id &&
    current.interval === interval &&
    (current.status === 'active' || (current.status === 'pending' && current.provider !== null))
  const checkoutProvider = current?.checkout_provider
  const gstRate = gstRateOf(current)
  const busy = stage !== 'idle' && stage !== 'review'

  // The toggle's "Save N%" follows the recommended plan's own two prices; left out when unknown.
  const hintPlan = plans.data?.find((plan) => plan.id === RECOMMENDED_PLAN_ID) ?? plans.data?.[0]
  const annualHint = hintPlan ? annualSavingLabel(hintPlan) : null
  const monthlyNote = (price: number) => `works out to ${formatPlanPrice(Math.round(price / 12))} a month`

  // Until a plan is paid for, preselect the one that fits the workspace's goals.
  const goals = onboarding.data?.goals ?? []
  const suggestedId =
    current && hasNoPaidPlan(current) && onboarding.isSuccess && plans.data
      ? plans.data.find((plan) => plan.id === suggestedPlanId(goals))?.id ?? null
      : null
  const suggested = plans.data?.find((plan) => plan.id === suggestedId)
  const highlightedId = suggestedId ?? RECOMMENDED_PLAN_ID
  // A retired plan (Starter, Growth, Pro) keeps working for existing subscribers but isn't sold any more.
  const retiredPlan = current && plans.data && isRetiredPlan(current.plan, plans.data) ? current.plan : null
  const trialOffer = current?.trial_offer
  const publicTrial = publicPlans.data?.trial ?? null

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        eyebrow={
          <Link to={`/app/w/${workspaceId}/billing`} className="inline-flex items-center gap-1 hover:text-ink">
            <ArrowLeft className="size-3" aria-hidden="true" /> Billing
          </Link>
        }
        title="Plans"
        description={`${gstRate > 0 ? `Prices are in rupees and don't include ${gstRate}% GST.` : 'Prices are in rupees, with no GST added.'} Plans are paid by auto-pay each month or year.`}
      />

      {!isOwner && <Notice title="View only">Only the workspace owner can choose or change the plan.</Notice>}

      {isOwner && current && isAwaitingPayment(current) && trialOffer?.can_buy_trial && (
        <Notice tone="success" title={trialHeadline(current)} action={<StartTrialButton size="sm" />}>
          Try the {current.plan.name} plan first, with no automatic charge after the trial
          {publicTrial
            ? `. After buying it, a monthly plan is ${publicTrial.first_month_discount_percent}% off for your first month.`
            : '.'}{' '}
          Or choose a plan below to start right away.
        </Notice>
      )}

      {isOwner && trialOffer?.offer && !active && (
        <Notice tone="success" title={`Your first month is ${trialOffer.offer.discount_percent}% off`}>
          Choose a monthly plan by {formatDate(trialOffer.offer.ends_at, timeZone)}. From the second month, the normal price is charged by
          auto-pay until you cancel.
        </Notice>
      )}

      {retiredPlan && current && (
        <Notice
          title={
            current.status === 'trialing'
              ? `Your trial is on the ${retiredPlan.name} plan, which is no longer offered`
              : `You're on the ${retiredPlan.name} plan, which is no longer offered`
          }
        >
          <p>
            {[...limitKeys.map((key) => limitLabel(key, retiredPlan.limits[key])), ...featureLabels(retiredPlan.features)].join(' · ')}
          </p>
          <p className="mt-1">
            {current.status === 'trialing'
              ? 'Choose one of the plans below before your trial ends.'
              : 'It keeps working as it is until you change plan. The plans below are the ones offered now.'}
          </p>
        </Notice>
      )}

      {isOwner && mustCancelFirst && (
        <Notice
          title="Your plan renews by auto-pay"
          action={
            <Link to={`/app/w/${workspaceId}/billing`} className={buttonClasses('secondary', 'sm')}>
              Go to Billing
            </Link>
          }
        >
          To change your plan, first cancel your current plan in Billing. You keep it until {periodEnd}, then your new plan starts with no
          gap.
        </Notice>
      )}

      {isOwner && startsLater && (
        <Notice title={`Your current plan runs until ${periodEnd}`}>
          A plan you choose now starts on {periodEnd}, paid by auto-pay. Before you pay, you&apos;ll see the first charge and its date.
        </Notice>
      )}

      {isOwner && resumePlan && stage === 'idle' && !mustCancelFirst && (
        <Notice
          tone="success"
          title="Billing details saved"
          action={
            <Button disabled={planPricePaise(resumePlan, interval) === null} onClick={() => void checkout(resumePlan, interval)}>
              Continue to payment
            </Button>
          }
        >
          Continue to pay for the {resumePlan.name} plan, billed {intervalLabels[interval].toLowerCase()}.
        </Notice>
      )}

      {busy && (
        <div role="status" className="flex items-center gap-3 rounded-lg border border-line bg-card px-4 py-3 text-sm text-ink">
          <Spinner size="sm" label="Checkout in progress" />
          {checkoutStageText(stage, provider)}
        </div>
      )}

      <SegmentedControl
        label="Billing cycle"
        value={interval}
        onValueChange={setBillingInterval}
        options={[
          { value: 'monthly', label: 'Monthly' },
          { value: 'annual', label: 'Annual', hint: annualHint ?? undefined },
        ]}
      />

      {suggested && goals.length > 0 && (
        <p className="text-sm text-ink-2">
          We&apos;ve picked <span className="font-medium text-ink">{suggested.name}</span> for what you want to do first:{' '}
          {goalLabel(goals)}. You can choose any plan.
        </p>
      )}

      {plans.isPending ? (
        <div className="grid gap-4 md:grid-cols-3" aria-busy="true" aria-label="Loading plans">
          {[0, 1, 2].map((index) => (
            <Skeleton key={index} className="h-80 w-full rounded-xl" />
          ))}
        </div>
      ) : plans.isError ? (
        <Notice
          tone="danger"
          role="alert"
          title="Couldn't load plans"
          action={
            <Button variant="secondary" size="sm" onClick={() => void plans.refetch()}>
              Try again
            </Button>
          }
        >
          {actionErrorMessage(plans.error)}
        </Notice>
      ) : (
        <ul className="grid gap-4 md:grid-cols-3">
          {plans.data.map((plan) => {
            const copy = planCopy(plan.id)
            const price = planPricePaise(plan, interval)
            const isCurrentPlan = isCurrent(plan)
            const highlighted = plan.id === highlightedId
            const saving = annualSavingLabel(plan)
            // The first-month offer applies to monthly plans that start now, never to a plan that starts later.
            const offer = interval === 'monthly' && !startsLater ? plan.first_month_offer : null
            return (
              <li
                key={plan.id}
                aria-label={`${plan.name} plan`}
                className={cn('flex flex-col rounded-xl border bg-card p-5', highlighted ? 'border-accent ring-1 ring-accent' : 'border-line')}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">{plan.name}</h2>
                  <div className="flex flex-wrap gap-1.5">
                    {isCurrentPlan ? (
                      <StatusBadge tone="green">Current plan</StatusBadge>
                    ) : (
                      <>
                        {plan.id === suggestedId && <StatusBadge tone="green">Suggested for you</StatusBadge>}
                        {plan.id === RECOMMENDED_PLAN_ID && <StatusBadge tone="blue">Recommended</StatusBadge>}
                      </>
                    )}
                  </div>
                </div>
                {copy?.blurb && <p className="mt-1 text-[13px] text-muted">{copy.blurb}</p>}
                {copy?.bestFor && (
                  <p className="mt-2 rounded-md bg-paper-2 px-2.5 py-1.5 text-[12.5px] leading-snug text-ink/80">
                    <span className="font-semibold text-ink">Best for:</span> {copy.bestFor}
                  </p>
                )}
                {offer ? (
                  <OfferPrice offer={offer} gstRate={gstRate} timeZone={timeZone} />
                ) : price === null ? (
                  <>
                    <p className="mt-4 font-display text-3xl font-semibold tracking-[-0.02em] text-muted">Not available</p>
                    <p className="text-[13px] text-muted">
                      {interval === 'annual' ? 'Annual' : 'Monthly'} billing can't be bought right now.
                    </p>
                  </>
                ) : (
                  <>
                    <p className="mt-4">
                      <span className="font-display text-3xl font-semibold tracking-[-0.02em] text-ink">{formatPlanPrice(price)}</span>
                      <span className="text-sm text-muted"> / {interval === 'annual' ? 'year' : 'month'}</span>
                    </p>
                    <p className="text-[13px] text-muted">
                      {[
                        gstRate > 0 && `+ ${gstRate}% GST`,
                        interval === 'annual' && monthlyNote(price),
                        interval === 'annual' ? saving : saving && `${saving} with annual billing`,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </p>
                  </>
                )}
                <ul className="mt-4 flex flex-col gap-1.5 border-t border-line-2 pt-4 text-sm">
                  {limitKeys.map((key) => (
                    <li key={key} className="font-medium text-ink">
                      {limitLabel(key, plan.limits[key])}
                    </li>
                  ))}
                </ul>
                {/* The same list as the landing page cards; plans without copy (retired ones) list their feature keys. */}
                <ul className="mt-3 flex flex-1 flex-col gap-2 text-[13.5px] leading-snug text-ink-2">
                  {(copy?.features ?? featureLabels(plan.features)).map((feature) => (
                    <li key={feature} className="flex gap-2">
                      <Check className="mt-0.5 size-3.5 shrink-0 text-accent" aria-hidden="true" />
                      {feature}
                    </li>
                  ))}
                </ul>
                {isOwner && (
                  <Button
                    className="mt-5 w-full"
                    variant={highlighted ? 'primary' : 'secondary'}
                    disabled={price === null || mustCancelFirst || (isCurrentPlan && !startsLater) || stage !== 'idle'}
                    loading={planId === plan.id && busy}
                    onClick={() => void checkout(plan, interval)}
                  >
                    {isCurrentPlan ? (startsLater ? `Continue ${plan.name}` : 'Current plan') : `Choose ${plan.name}`}
                  </Button>
                )}
              </li>
            )
          })}
        </ul>
      )}

      <p className="text-sm text-ink-2">
        Need more numbers or seats?{' '}
        <a href={`mailto:${site.email.sales}`} className="font-medium text-accent-2 underline-offset-2 hover:underline">
          Talk to sales
        </a>
      </p>

      <p className="text-[13px] text-muted">
        {checkoutProvider === 'cashfree'
          ? "Payments are processed by Cashfree. You pay for a month or a year at a time; nothing is charged automatically. We'll email you before your plan ends."
          : 'Payments are processed by Razorpay. Plans are charged by auto-pay (UPI AutoPay or card) each month or year until you cancel. Cancel any time in Billing.'}{' '}
        Under Meta&apos;s current pricing, WhatsApp message charges are billed by Meta to your own WhatsApp Business Account, not by{' '}
        {site.name}.
      </p>

      {review && stage === 'review' && (
        <CheckoutTermsDialog review={review} error={payError} gstRate={gstRate} onConfirm={() => void confirm()} onClose={cancel} />
      )}
    </div>
  )
}

/** The normal price crossed out, the first-month price beside it, then the price from the second month. */
function OfferPrice({ offer, gstRate, timeZone }: { offer: FirstMonthOffer; gstRate: number; timeZone: string }) {
  return (
    <>
      <p className="mt-4 flex flex-wrap items-baseline gap-x-2">
        <s className="text-lg text-muted">
          <span className="sr-only">Normally </span>
          {formatPlanPrice(offer.list_price_paise)}
        </s>
        <span className="font-display text-3xl font-semibold tracking-[-0.02em] text-ink">{formatPlanPrice(offer.subtotal_paise)}</span>
        <span className="text-sm text-muted">for your first month</span>
      </p>
      <p className="text-[13px] text-ink-2">
        then {formatPlanPrice(offer.list_price_paise)} a month from {formatDate(offer.first_period_end, timeZone)} by auto-pay
        {gstRate > 0 && ` · + ${gstRate}% GST`}
      </p>
      <p className="mt-1">
        <StatusBadge tone="green">{offer.discount_percent}% off your first month</StatusBadge>
      </p>
    </>
  )
}
