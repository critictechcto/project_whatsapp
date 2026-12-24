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

/** Rupees as "₹1,999", or "₹999.50" when there are paise. */
export function formatRupees(amount: number) {
  return Number.isInteger(amount) ? formatINR(amount) : `₹${paise.format(amount)}`
}

/** "₹99", or "₹99 plus GST" when GST is charged. */
export function trialPrice(trial: TrialTerms, gstRate: number) {
  const amount = formatRupees(trial.price)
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

/**
 * The line under the hero's button: "14-day trial of Complete for ₹99, then 50% off your first month";
 * without trial terms, the same promise with no numbers.
 */
export function trialHeroLine(trial: TrialTerms | null, gstRate: number) {
  return trial
    ? `${trialShortLine(trial, gstRate)}, then ${trial.firstMonthDiscountPercent}% off your first month`
    : `A paid trial of ${trialPlanName}, then a lower first month`
}

/**
 * The discounted first month's price before GST, in paise, as the backend computes it
 * (docs/contracts/billing-paid-trial.md, "Money amounts"): the discount is `list × percent / 100`
 * rounded half up to the paisa (the promo codes' rule, `promo_codes.discount_for`), taken off the list price.
 */
export function firstMonthSubtotalPaise(listPaise: number, percent: number) {
  return listPaise - Math.floor((listPaise * percent + 50) / 100)
}

/** The backend offers no discounted first month below ₹1 (100 paise). */
const MIN_OFFER_PAISE = 100

/**
 * A monthly plan card's note: "First month ₹999.50 after the trial, then ₹1,999/month by auto-pay"
 * (", plus GST" when GST is charged; the section's description already says prices exclude GST).
 * Without trial terms, or when the offer would be under ₹1, how the plan is billed.
 */
export function monthlyPlanNote(monthly: number, trial: TrialTerms | null, gstRate: number) {
  if (trial) {
    const subtotal = firstMonthSubtotalPaise(Math.round(monthly * 100), trial.firstMonthDiscountPercent)
    if (subtotal >= MIN_OFFER_PAISE) {
      const plusGst = gstRate > 0 ? ', plus GST' : ''
      return `First month ${formatRupees(subtotal / 100)} after the trial, then ${formatRupees(monthly)}/month by auto-pay${plusGst}`
    }
  }
  return 'Billed monthly by auto-pay'
}

/** An annual plan card's note; with trial terms it says plainly that the first-month discount is for monthly plans. */
export function annualPlanNote(annualTotal: number, trial: TrialTerms | null) {
  const billed = `Billed ${formatRupees(annualTotal)} yearly by auto-pay`
  return trial ? `${billed}. The ${trial.firstMonthDiscountPercent}% first-month discount is for monthly plans.` : billed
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
