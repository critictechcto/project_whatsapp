import { useSyncExternalStore } from 'react'
import type { components } from '../../../api/schema'
import { env } from '../../../config/env'

/**
 * Plan prices and Meta's rates for the landing page. Razorpay plans are the only source of prices: the
 * backend reads them and serves them without authentication at `GET /api/v1/billing/public-plans/`
 * (docs/contracts/billing-razorpay.md), together with Meta's current rates for India. This uses plain
 * `fetch` so the landing bundle never pulls in the dashboard's API client.
 */

type PublicPlansResponse = components['schemas']['PublicPlans']

/** One plan as the landing page needs it. Rupee prices are before GST; null when that interval can't be bought. */
export type PlanPrices = {
  monthly: number | null
  annual: number | null
  /** WhatsApp numbers included; null means unlimited or unknown. */
  numbers: number | null
  /** Plan feature keys from the API (`commerce`, `campaigns`, ...). */
  features: string[]
}

/** Meta's per-message rates for India in rupees, before GST, under Meta's current pricing. */
export type MetaRates = {
  marketing: number
  utility: number
  authentication: number
  service: number
  /** Service replies Meta doesn't charge for, per number each month. */
  freeServicePerNumber: number
  /** ISO date the rates apply from, e.g. "2026-10-01". */
  asOf: string
}

export type PublicPrices = {
  gstRatePercent: number
  /** Keyed by plan id ('seller', 'marketer', 'complete'), matching `plans` in config/site.ts. */
  byPlan: Record<string, PlanPrices>
  /** Null when the response has no usable rates. */
  metaRates: MetaRates | null
}

export type PublicPricesState =
  | { status: 'loading' }
  | { status: 'ready'; prices: PublicPrices }
  | { status: 'unavailable' }

/** Where the prices come from, or null when this build shows none (mock mode without VITE_PRICING_API_URL). */
export function publicPlansUrl(): string | null {
  const origin = env.pricingApiUrl
  return origin === null ? null : `${origin}/api/v1/billing/public-plans/`
}

const toRupees = (paise: unknown) => (typeof paise === 'number' && Number.isFinite(paise) && paise > 0 ? paise / 100 : null)

const toRate = (value: unknown) => {
  const rate = typeof value === 'string' || typeof value === 'number' ? Number(value) : NaN
  return Number.isFinite(rate) && rate >= 0 ? rate : null
}

/** Meta's rates from the response, or null when any of them is missing or malformed. */
export function parseMetaRates(body: unknown): MetaRates | null {
  const data = body as Partial<PublicPlansResponse['meta_rates']> | null | undefined
  if (!data || typeof data !== 'object') return null
  const marketing = toRate(data.marketing)
  const utility = toRate(data.utility)
  const authentication = toRate(data.authentication)
  const service = toRate(data.service)
  const free = data.free_service_per_number
  const asOf = data.as_of
  if (marketing === null || utility === null || authentication === null || service === null) return null
  if (typeof free !== 'number' || !Number.isInteger(free) || free < 0) return null
  if (typeof asOf !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(asOf)) return null
  return { marketing, utility, authentication, service, freeServicePerNumber: free, asOf }
}

/** Reads the API response defensively: anything unexpected becomes "no price" rather than a wrong one. */
export function parsePublicPlans(body: unknown): PublicPrices {
  const data = body as Partial<PublicPlansResponse> | null
  if (!data || !Array.isArray(data.plans)) throw new Error('Unexpected public plans response')
  const byPlan: Record<string, PlanPrices> = {}
  for (const plan of data.plans) {
    if (!plan || typeof plan.id !== 'string') continue
    const numbers = plan.limits?.whatsapp_numbers
    byPlan[plan.id] = {
      monthly: toRupees(plan.monthly_price_paise),
      annual: toRupees(plan.annual_price_paise),
      numbers: typeof numbers === 'number' && Number.isInteger(numbers) && numbers > 0 ? numbers : null,
      features: Array.isArray(plan.features) ? plan.features.filter((key): key is string => typeof key === 'string') : [],
    }
  }
  const gst = data.gst_rate_percent
  return {
    gstRatePercent: typeof gst === 'number' && gst >= 0 ? gst : 0,
    byPlan,
    metaRates: parseMetaRates(data.meta_rates),
  }
}

export async function fetchPublicPrices(url: string, signal?: AbortSignal): Promise<PublicPrices> {
  // Public data: no cookies and no auth headers (the endpoint answers with Access-Control-Allow-Origin: *).
  const response = await fetch(url, { credentials: 'omit', headers: { Accept: 'application/json' }, signal })
  if (!response.ok) throw new Error(`Public plans request failed with ${response.status}`)
  return parsePublicPlans(await response.json())
}

/**
 * The annual discount to advertise: the largest saving of a year over twelve months across the plans,
 * as a whole percent rounded down. Null when no plan has both prices or a year saves nothing.
 */
export function annualSavingPercent(byPlan: Record<string, PlanPrices> | undefined): number | null {
  let best: number | null = null
  for (const prices of Object.values(byPlan ?? {})) {
    if (!prices.monthly || !prices.annual) continue
    // The epsilon keeps an exact 20% from flooring to 19 through floating-point error.
    const saving = Math.floor((1 - prices.annual / (prices.monthly * 12)) * 100 + 1e-9)
    if (saving > 0 && (best === null || saving > best)) best = saving
  }
  return best
}

/** Coming back to the tab re-checks prices at most this often. */
const REFRESH_AFTER_MS = 30_000

// One request shared by every section that shows prices (pricing cards, cost estimate). The store
// starts when its first reader mounts and resets when the last one unmounts.
const LOADING: PublicPricesState = { status: 'loading' }
let state: PublicPricesState = LOADING
const listeners = new Set<() => void>()
let stop: (() => void) | null = null

function setState(next: PublicPricesState) {
  state = next
  for (const listener of listeners) listener()
}

function start(): () => void {
  const url = publicPlansUrl()
  if (!url) {
    setState({ status: 'unavailable' })
    return () => {}
  }
  const controller = new AbortController()
  let lastLoadedAt = 0
  let loaded = false
  const load = () => {
    lastLoadedAt = Date.now()
    fetchPublicPrices(url, controller.signal).then(
      (prices) => {
        if (controller.signal.aborted) return
        loaded = true
        setState({ status: 'ready', prices })
      },
      () => {
        // A failed refresh keeps the prices already shown.
        if (!controller.signal.aborted && !loaded) setState({ status: 'unavailable' })
      },
    )
  }
  // Prices can change in admin while the page is open: check again when the visitor comes back.
  const onVisible = () => {
    if (document.visibilityState === 'visible' && Date.now() - lastLoadedAt >= REFRESH_AFTER_MS) load()
  }
  load()
  document.addEventListener('visibilitychange', onVisible)
  return () => {
    document.removeEventListener('visibilitychange', onVisible)
    controller.abort()
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  if (listeners.size === 1) stop = start()
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      stop?.()
      stop = null
      state = LOADING
    }
  }
}

/**
 * Prices and Meta's rates. Always 'loading' on the server and while hydrating (so the markup matches);
 * the request starts after mount and is shared by every reader. The backend answers with `no-cache`
 * and an ETag, so every load and refresh sees the current prices.
 */
export function usePublicPrices(): PublicPricesState {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => LOADING,
  )
}
