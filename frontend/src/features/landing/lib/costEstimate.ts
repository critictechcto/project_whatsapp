import type { MetaRates } from './pricing'

/**
 * The maths behind the cost estimate section. Everything is in whole rupees per month, before GST:
 * each line is rounded once, and totals add the rounded lines, so what the page shows always adds up.
 */

export const MESSAGE_CATEGORIES = ['marketing', 'utility', 'authentication', 'service'] as const
export type MessageCategory = (typeof MESSAGE_CATEGORIES)[number]
export type MessageCounts = Record<MessageCategory, number>

/**
 * The typical provider: averages of the public prices of popular Indian WhatsApp API providers,
 * checked 30 Nov 2026 (docs/product/pricing-research.md, "Competitors"). Visitors can change each one.
 * - Plan: the mean of five paid entry plans (about ₹1,166 to ₹3,000 a month), rounded to ₹2,150.
 * - Markup on Meta's rates: published or measured markups run about 10% to 30%; 20% is the middle.
 * - Store or chatbot add-on: ₹2,500 a month, where it is sold separately.
 * Re-check them when docs/product/pricing-research.md is updated. Never name a provider on the page.
 */
export const TYPICAL_PLAN_PER_MONTH = 2150
export const DEFAULT_MARKUP_PERCENT = 20
export const MAX_MARKUP_PERCENT = 40
export const DEFAULT_STORE_ADD_ON = 2500

export type CostEstimateInput = {
  /** The plan's price per month (an annual price divided by 12). */
  planPerMonth: number
  counts: MessageCounts
  /** WhatsApp numbers, for Meta's free service replies per number. */
  numbers: number
  rates: MetaRates
  /** The typical provider's plan price per month. */
  typicalPlanPerMonth: number
  /** Example markup on Meta's rates that a typical provider adds, in percent. */
  markupPercent: number
  /** Example monthly add-on a typical provider charges for a store or chatbot; 0 when not compared. */
  storeAddOn: number
}

export type MetaLine = {
  category: MessageCategory
  count: number
  /** Messages Meta charges for: all of them, except service replies inside the free allowance. */
  charged: number
  rate: number
  /** What Meta charges, at cost. */
  cost: number
  /** The same messages with the example markup. */
  markedUp: number
}

export type CostEstimate = {
  lines: MetaLine[]
  freeServiceReplies: number
  planPerMonth: number
  metaAtCost: number
  /** UpChatz plan + Meta's charges at cost. */
  total: number
  typical: { plan: number; meta: number; storeAddOn: number; total: number }
  /** How much less the UpChatz total is than the typical provider; never negative. */
  savingPerMonth: number
  savingPerYear: number
  /** The saving as a whole percent of the typical total, rounded down; 0 when there is no saving. */
  savingPercent: number
}

const wholeCount = (value: number) => (Number.isFinite(value) && value > 0 ? Math.floor(value) : 0)

export function estimateCost(input: CostEstimateInput): CostEstimate {
  const numbers = Math.max(1, wholeCount(input.numbers))
  const markup = Math.min(Math.max(Number.isFinite(input.markupPercent) ? input.markupPercent : 0, 0), MAX_MARKUP_PERCENT)
  const freeServiceReplies = input.rates.freeServicePerNumber * numbers
  const planPerMonth = Math.round(Math.max(0, input.planPerMonth))
  const storeAddOn = Math.round(Math.max(0, Number.isFinite(input.storeAddOn) ? input.storeAddOn : 0))
  const typicalPlan = Math.round(Math.max(0, Number.isFinite(input.typicalPlanPerMonth) ? input.typicalPlanPerMonth : 0))

  const lines = MESSAGE_CATEGORIES.map((category): MetaLine => {
    const count = wholeCount(input.counts[category])
    const charged = category === 'service' ? Math.max(0, count - freeServiceReplies) : count
    const rate = input.rates[category]
    return {
      category,
      count,
      charged,
      rate,
      cost: Math.round(charged * rate),
      markedUp: Math.round(charged * rate * (1 + markup / 100)),
    }
  })

  const metaAtCost = lines.reduce((sum, line) => sum + line.cost, 0)
  const typicalMeta = lines.reduce((sum, line) => sum + line.markedUp, 0)
  const total = planPerMonth + metaAtCost
  const typicalTotal = typicalPlan + typicalMeta + storeAddOn
  const savingPerMonth = Math.max(0, typicalTotal - total)

  return {
    lines,
    freeServiceReplies,
    planPerMonth,
    metaAtCost,
    total,
    typical: { plan: typicalPlan, meta: typicalMeta, storeAddOn, total: typicalTotal },
    savingPerMonth,
    savingPerYear: savingPerMonth * 12,
    savingPercent: savingPerMonth > 0 && typicalTotal > 0 ? Math.floor((savingPerMonth / typicalTotal) * 100) : 0,
  }
}

/** A plan's price per month for a billing period, or null when it can't be bought that way. */
export function planPerMonth(prices: { monthly: number | null; annual: number | null } | undefined, billing: 'monthly' | 'annual') {
  if (!prices) return null
  if (billing === 'monthly') return prices.monthly
  return prices.annual === null ? null : prices.annual / 12
}

/** Plans with the store get the example store add-on in the comparison. */
export const hasStore = (features: string[]) => features.includes('commerce')
/** Plans with campaigns or keyword automations. */
export const hasEngage = (features: string[]) =>
  features.includes('campaigns') || features.includes('scheduled_campaigns') || features.includes('keyword_automations')
