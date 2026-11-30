// Test fixture: the public plans response as the backend serves it for the Seller / Marketer / Complete
// catalogue (docs/contracts/billing-razorpay.md). Used by the pricing and cost estimate tests only.
import { HttpResponse } from 'msw'
import { plans } from '../../../config/site'
import { apiUrl, http } from '../../../mocks/utils'

/** Rupee prices per plan (paise in the API). */
export const fixtureMonthly: Record<string, number> = { seller: 1499, marketer: 999, complete: 1999 }
export const fixtureAnnual: Record<string, number> = { seller: 14390, marketer: 9590, complete: 19190 }

const fixtureNumbers: Record<string, number> = { seller: 1, marketer: 1, complete: 2 }
const fixtureFeatures: Record<string, string[]> = {
  seller: ['commerce', 'analytics'],
  marketer: ['campaigns', 'scheduled_campaigns', 'keyword_automations', 'analytics'],
  complete: ['commerce', 'campaigns', 'scheduled_campaigns', 'keyword_automations', 'analytics'],
}

export const fixtureMetaRates = {
  marketing: '0.8631',
  utility: '0.1150',
  authentication: '0.1150',
  service: '0.1150',
  free_service_per_number: 1000,
  as_of: '2026-10-01',
}

type PlanOverride = { monthly_price_paise?: number | null; annual_price_paise?: number | null }

export function publicPlansBody(overrides: Record<string, PlanOverride> = {}, metaRates: unknown = fixtureMetaRates) {
  return {
    gst_rate_percent: 0,
    plans: plans.map((plan) => ({
      id: plan.id,
      name: plan.name,
      monthly_price_paise: fixtureMonthly[plan.id] * 100,
      annual_price_paise: fixtureAnnual[plan.id] * 100,
      limits: { whatsapp_numbers: fixtureNumbers[plan.id], members: plan.id === 'complete' ? 5 : 3, contacts: null },
      features: fixtureFeatures[plan.id],
      ...overrides[plan.id],
    })),
    meta_rates: metaRates,
  }
}

/** MSW handler for `GET /api/v1/billing/public-plans/`, counting requests when `onRequest` is given. */
export function publicPlansHandler(
  overrides: Record<string, PlanOverride> = {},
  { metaRates = fixtureMetaRates as unknown, onRequest }: { metaRates?: unknown; onRequest?: () => void } = {},
) {
  return http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => {
    onRequest?.()
    return HttpResponse.json(publicPlansBody(overrides, metaRates))
  })
}
