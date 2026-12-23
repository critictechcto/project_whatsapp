import { plans, trialPlanId } from '../../../config/site'
import { formatINR } from '../../../lib/format'
import type { TrialTerms } from './pricing'

/*
 * Copy for the paid trial (docs/contracts/billing-paid-trial.md). Every number comes from
 * `public-plans.trial`, which arrives after hydration; without it (prerender, first client render, slow
 * or failed request, trial off sale) the same sentences read well with no numbers. Never call the trial
 * free. GST is mentioned only when it is charged.
 */

/** The label of every sign-up button on the public site. */
export const TRIAL_CTA = 'Start your trial'

/** Name of the plan the trial gives (Complete). */
export const trialPlanName = plans.find((plan) => plan.id === trialPlanId)?.name ?? 'Complete'

const paise = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** "₹99", or "₹99 plus GST" when GST is charged. */
export function trialPrice(trial: TrialTerms, gstRate: number) {
  const amount = Number.isInteger(trial.price) ? formatINR(trial.price) : `₹${paise.format(trial.price)}`
  return gstRate > 0 ? `${amount} plus GST` : amount
}

const dayCount = (days: number) => `${days} ${days === 1 ? 'day' : 'days'}`

/** "a 14-day trial of the Complete plan for ₹99", else "a paid trial of the Complete plan". */
export function trialOfPlan(trial: TrialTerms | null, gstRate: number) {
  return trial
    ? `a ${trial.days}-day trial of the ${trialPlanName} plan for ${trialPrice(trial, gstRate)}`
    : `a paid trial of the ${trialPlanName} plan`
}

/** First item of the closing call to action's short line. */
export function trialShortLine(trial: TrialTerms | null, gstRate: number) {
  return trial
    ? `${trial.days}-day trial of ${trialPlanName} for ${trialPrice(trial, gstRate)}`
    : `Paid trial of ${trialPlanName}`
}

/** When the first-month offer can be used, e.g. "during the trial or within 7 days after it". */
function offerWindow(trial: TrialTerms | null) {
  if (!trial) return 'during the trial or shortly after it'
  if (trial.offerDaysAfterTrial === 0) return 'during the trial'
  return `during the trial or within ${dayCount(trial.offerDaysAfterTrial)} after it`
}

export type TrialStep = { title: string; body: string }

/** The pricing section's "How the trial works": trial, first month, then the normal price, and annual plans. */
export function trialSteps(trial: TrialTerms | null, gstRate: number): TrialStep[] {
  return [
    {
      title: trial ? `${trial.days}-day trial for ${trialPrice(trial, gstRate)}` : 'A paid trial',
      body: `The ${trialPlanName} plan with all its features, for a single payment. Nothing is charged automatically when the trial ends.`,
    },
    {
      title: trial ? `${trial.firstMonthDiscountPercent}% off your first month` : 'A lower first month',
      body: `Subscribe monthly to any plan ${offerWindow(trial)}. You pay the discounted first month when you set up auto-pay.`,
    },
    {
      title: 'Then the normal price',
      body: 'From the second month, your plan’s monthly price, charged by auto-pay. Cancel any time: you keep access until the end of the paid month and aren’t charged again.',
    },
    {
      title: 'Annual plans',
      body: 'Charged yearly by auto-pay at the normal price. The first-month discount applies to monthly plans.',
    },
  ]
}
