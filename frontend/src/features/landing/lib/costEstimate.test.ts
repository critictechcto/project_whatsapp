import { describe, expect, it } from 'vitest'
import { estimateCost, hasEngage, hasStore, planPerMonth, type CostEstimateInput } from './costEstimate'
import type { MetaRates } from './pricing'

const rates: MetaRates = {
  marketing: 0.8631,
  utility: 0.115,
  authentication: 0.115,
  service: 0.115,
  freeServicePerNumber: 1000,
  asOf: '2026-10-01',
}

const input = (overrides: Partial<CostEstimateInput> = {}): CostEstimateInput => ({
  planPerMonth: 1999,
  counts: { marketing: 2000, utility: 1000, authentication: 0, service: 1500 },
  numbers: 2,
  rates,
  typicalPlanPerMonth: 2150,
  markupPercent: 20,
  storeAddOn: 2500,
  ...overrides,
})

describe('estimateCost', () => {
  it('adds Meta’s charges at cost to the plan, with service replies inside the free allowance at ₹0', () => {
    const estimate = estimateCost(input())

    expect(estimate.freeServiceReplies).toBe(2000)
    expect(estimate.lines.map((line) => [line.category, line.charged, line.cost])).toEqual([
      ['marketing', 2000, 1726],
      ['utility', 1000, 115],
      ['authentication', 0, 0],
      ['service', 0, 0],
    ])
    expect(estimate.metaAtCost).toBe(1841)
    expect(estimate.total).toBe(1999 + 1841)
  })

  it('charges only the service replies above 1,000 per number', () => {
    const estimate = estimateCost(input({ numbers: 1, counts: { marketing: 0, utility: 0, authentication: 0, service: 1600 } }))
    const service = estimate.lines.find((line) => line.category === 'service')!
    expect(service).toMatchObject({ count: 1600, charged: 600, cost: 69, markedUp: 83 })
    expect(estimate.metaAtCost).toBe(69)
  })

  it('compares with the typical provider’s average plan price, markup and store add-on', () => {
    const estimate = estimateCost(input())

    expect(estimate.typical).toEqual({ plan: 2150, meta: 2071 + 138, storeAddOn: 2500, total: 2150 + 2209 + 2500 })
    expect(estimate.savingPerMonth).toBe(6859 - 3840)
    expect(estimate.savingPerYear).toBe((6859 - 3840) * 12)
    expect(estimate.savingPercent).toBe(44)
  })

  it('never reports a negative saving, and none at the same plan price without a markup or add-on', () => {
    const none = estimateCost(input({ typicalPlanPerMonth: 1999, markupPercent: 0, storeAddOn: 0 }))
    expect(none.savingPerMonth).toBe(0)
    expect(none.savingPercent).toBe(0)
    expect(none.typical.total).toBe(none.total)

    const negative = estimateCost(input({ typicalPlanPerMonth: -500, markupPercent: -50, storeAddOn: -1000 }))
    expect(negative.savingPerMonth).toBe(0)
    expect(negative.typical.storeAddOn).toBe(0)
    expect(negative.typical.plan).toBe(0)
  })

  it('caps the markup at 40% and cleans odd input', () => {
    const capped = estimateCost(input({ markupPercent: 90, storeAddOn: 0, counts: { marketing: 1000, utility: 0, authentication: 0, service: 0 } }))
    expect(capped.typical.meta).toBe(Math.round(1000 * 0.8631 * 1.4))

    const odd = estimateCost(input({ numbers: 0, counts: { marketing: Number.NaN, utility: -5, authentication: 10.7, service: 1200 } }))
    // At least one number; counts are whole and never negative.
    expect(odd.freeServiceReplies).toBe(1000)
    expect(odd.lines.map((line) => line.charged)).toEqual([0, 0, 10, 200])
  })

  it('rounds an annual plan price per month', () => {
    expect(planPerMonth({ monthly: 1999, annual: 19190 }, 'annual')).toBeCloseTo(1599.17)
    expect(estimateCost(input({ planPerMonth: 19190 / 12 })).planPerMonth).toBe(1599)
    expect(planPerMonth({ monthly: 1999, annual: null }, 'annual')).toBeNull()
    expect(planPerMonth({ monthly: null, annual: 19190 }, 'monthly')).toBeNull()
    expect(planPerMonth(undefined, 'monthly')).toBeNull()
  })

  it('knows which plans have the store and which have campaigns', () => {
    expect(hasStore(['commerce', 'analytics'])).toBe(true)
    expect(hasStore(['campaigns'])).toBe(false)
    expect(hasEngage(['keyword_automations'])).toBe(true)
    expect(hasEngage(['commerce', 'analytics'])).toBe(false)
  })
})
