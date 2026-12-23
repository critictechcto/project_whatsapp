import type { Schemas } from '../api/types'

/**
 * The mock plan catalogue (docs/contracts/billing-razorpay.md, "Plan catalogue"). Prices are in paise
 * before GST; in production they come only from Razorpay plans. Legacy plans are inactive: they're
 * absent from `plans/` and `public-plans/`, but existing subscriptions keep them.
 */
type Plan = Schemas['Plan']

const marketing = ['campaigns', 'scheduled_campaigns', 'keyword_automations']

/** Active plans in display (sort) order: Marketer 10, Seller 20, Complete 30. */
export const mockPlans: Plan[] = [
  {
    id: 'marketer',
    name: 'Marketer',
    monthly_price_paise: 99_900,
    annual_price_paise: 959_000,
    limits: { whatsapp_numbers: 1, members: 3, contacts: null },
    features: [...marketing, 'analytics'],
    first_month_offer: null,
  },
  {
    id: 'seller',
    name: 'Seller',
    monthly_price_paise: 149_900,
    annual_price_paise: 1_439_000,
    limits: { whatsapp_numbers: 1, members: 3, contacts: null },
    features: ['commerce', 'analytics', 'chatbot_flows'],
    first_month_offer: null,
  },
  {
    id: 'complete',
    name: 'Complete',
    monthly_price_paise: 199_900,
    annual_price_paise: 1_919_000,
    limits: { whatsapp_numbers: 2, members: 5, contacts: null },
    features: ['commerce', ...marketing, 'analytics', 'chatbot_flows'],
    first_month_offer: null,
  },
]

const legacyAll = ['scheduled_campaigns', 'keyword_automations', 'api_access', 'commerce', 'analytics', 'chatbot_flows']

/** Retired plans (`is_active=False`) with their stored features, as the backend keeps them. */
export const mockLegacyPlans: Plan[] = [
  {
    id: 'starter',
    name: 'Starter',
    monthly_price_paise: 99_900,
    annual_price_paise: 999_000,
    limits: { whatsapp_numbers: 1, members: 2, contacts: 5000 },
    features: ['commerce'],
    first_month_offer: null,
  },
  {
    id: 'growth',
    name: 'Growth',
    monthly_price_paise: 249_900,
    annual_price_paise: 2_499_000,
    limits: { whatsapp_numbers: 2, members: 5, contacts: 25000 },
    features: legacyAll,
    first_month_offer: null,
  },
  {
    id: 'pro',
    name: 'Pro',
    monthly_price_paise: 599_900,
    annual_price_paise: 5_999_000,
    limits: { whatsapp_numbers: 5, members: 15, contacts: 100000 },
    features: legacyAll,
    first_month_offer: null,
  },
]

/** The trial plan (`TRIAL_PLAN_SLUG`). */
export const MOCK_TRIAL_PLAN_ID = 'complete'

/** Any plan by id, active or legacy. */
export function mockPlanById(id: string): Plan | undefined {
  return mockPlans.find((plan) => plan.id === id) ?? mockLegacyPlans.find((plan) => plan.id === id)
}

/** Meta's rate card as `PublicPlans.meta_rates` returns it (INR per message before GST). */
export const mockMetaRates: Schemas['MetaRates'] = {
  marketing: '0.8631',
  utility: '0.1150',
  authentication: '0.1150',
  service: '0.1150',
  free_service_per_number: 1000,
  as_of: '2026-10-01',
}
