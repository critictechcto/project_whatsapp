import { plans as sitePlans } from '../../../config/site'
import type { Schemas } from '../../../api/types'

export type Plan = Schemas['Plan']
export type Subscription = Schemas['Subscription']
export type BillingInterval = Schemas['BillingIntervalEnum']
type WorkspaceGoal = Schemas['WorkspaceGoalEnum']

const grouping = new Intl.NumberFormat('en-IN')

const nouns: Record<string, [string, string]> = {
  whatsapp_numbers: ['WhatsApp number', 'WhatsApp numbers'],
  members: ['team member', 'team members'],
  contacts: ['contact', 'contacts'],
}

/** "2 WhatsApp numbers", "1,00,000 contacts", "Unlimited contacts". */
export function limitLabel(key: string, value: number | null): string {
  const [one, many] = nouns[key] ?? [key.replace(/_/g, ' '), key.replace(/_/g, ' ')]
  if (value === null) return `Unlimited ${many}`
  return `${grouping.format(value)} ${value === 1 ? one : many}`
}

const featureNames: Record<string, string> = {
  campaigns: 'Campaigns',
  scheduled_campaigns: 'Scheduled campaigns',
  keyword_automations: 'Keyword automations',
  commerce: 'Sell on WhatsApp',
  analytics: 'Analytics reports',
  chatbot_flows: 'Chatbot flows',
}

// Plan features not shown to customers: `api_access` is checked nowhere (every plan has the developer
// API, by the plan's other features; docs/contracts/developer-api.md).
const hiddenFeatures = new Set(['api_access'])

/** A plan's features as display names, without the hidden ones. */
export function featureLabels(features: string[]): string[] {
  return features.filter((key) => !hiddenFeatures.has(key)).map(featureLabel)
}

/** Display name of a plan feature key ("scheduled_campaigns" -> "Scheduled campaigns"). */
export function featureLabel(key: string): string {
  if (featureNames[key]) return featureNames[key]
  const words = key.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export const usageLabels: Record<string, string> = {
  whatsapp_numbers: 'WhatsApp numbers',
  members: 'Team members',
  contacts: 'Contacts',
}

/** Price before GST for an interval, or null when that interval can't be bought right now. */
export function planPricePaise(plan: Plan, interval: BillingInterval): number | null {
  return interval === 'annual' ? plan.annual_price_paise : plan.monthly_price_paise
}

export const intervalLabels: Record<BillingInterval, string> = { monthly: 'Monthly', annual: 'Annual' }

/**
 * Whole percent saved by paying a year at once, from the plan's own two prices
 * (1 − annual ÷ 12 months), or null when either price is unknown or annual saves nothing.
 */
export function annualSavingPercent(plan: Plan): number | null {
  const { monthly_price_paise: monthly, annual_price_paise: annual } = plan
  if (!monthly || !annual) return null
  // Floored like the landing page, so the saving is never overstated; the epsilon keeps an exact 20% from flooring to 19.
  const percent = Math.floor((1 - annual / (monthly * 12)) * 100 + 1e-9)
  return percent > 0 ? percent : null
}

/** "Save 20%" for a plan, or null. */
export function annualSavingLabel(plan: Plan): string | null {
  const percent = annualSavingPercent(plan)
  return percent === null ? null : `Save ${percent}%`
}

/** The plan the Plans page marks as recommended (docs/contracts/billing-razorpay.md, "Plan catalogue"). */
export const RECOMMENDED_PLAN_ID = 'complete'

/**
 * The plan to preselect for a workspace that hasn't chosen one yet, from its onboarding goals: only
 * `sell` → Seller; `marketing` and/or `support` without `sell` → Marketer; `sell` plus another goal, or
 * no goals → Complete.
 */
export function suggestedPlanId(goals: readonly WorkspaceGoal[] | undefined): string {
  const chosen = new Set(goals ?? [])
  const sell = chosen.has('sell')
  const other = chosen.has('marketing') || chosen.has('support')
  if (sell && !other) return 'seller'
  if (other && !sell) return 'marketer'
  return RECOMMENDED_PLAN_ID
}

/** True until the workspace pays for a plan: before the trial, a trial, or a trial that ended without one. */
export function hasNoPaidPlan(subscription: Subscription): boolean {
  if (subscription.status === 'awaiting_payment' || subscription.status === 'trialing') return true
  return subscription.status === 'expired' && !subscription.current_period_end && subscription.provider === null
}

/** A plan that is no longer offered: not among the plans the API lists for sale. */
export function isRetiredPlan(plan: Pick<Plan, 'id'>, offered: readonly Pick<Plan, 'id'>[]): boolean {
  return !offered.some((candidate) => candidate.id === plan.id)
}

/** Names of the offered plans that include a feature, in display order ("Marketer and Complete"). */
export function plansWithFeatureLabel(plans: readonly Plan[], feature: string): string | null {
  const names = plans.filter((plan) => plan.features.includes(feature)).map((plan) => plan.name)
  if (names.length === 0) return null
  if (names.length === 1) return names[0]
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** Marketing blurb from `config/site.ts` matched by id (prices always come from the API); undefined when missing. */
export function planCopy(planId: string) {
  return sitePlans.find((plan) => plan.id === planId)
}

/** Whole days until `iso` (0 when it's today or past), or null. */
export function daysUntil(iso: string | null | undefined): number | null {
  if (!iso) return null
  return Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000))
}

export function isFutureDate(iso: string | null | undefined): boolean {
  return Boolean(iso) && new Date(iso as string).getTime() > Date.now()
}
