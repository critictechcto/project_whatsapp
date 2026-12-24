import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { HttpResponse } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { plans, site } from '../../../config/site'
import { formatINR } from '../../../lib/format'
import { server } from '../../../mocks/node'
import { apiUrl, http } from '../../../mocks/utils'
import { annualSavingPercent, parsePublicPlans, parseTrial, publicPlansUrl } from '../lib/pricing'
import { fixtureAnnual, fixtureMonthly, fixtureTrial, publicPlansBody, publicPlansHandler } from '../lib/publicPlansFixture'
import { annualPlanNote, firstMonthSubtotalPaise, monthlyPlanNote } from '../lib/trialCopy'
import { CostCalculator } from '../../pricing-calculator/CostCalculator'
import { Pricing } from './Pricing'

function mockReducedMotion(reduce: boolean) {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: reduce && query.includes('prefers-reduced-motion: reduce'),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as MediaQueryList,
  )
}

// Rupee prices the public plans endpoint returns (paise in the API).
const annual = (id: string) => fixtureAnnual[id]
const monthlyPrices = plans.map((plan) => formatINR(fixtureMonthly[plan.id]))
const annualPerMonth = plans.map((plan) => formatINR(Math.round(annual(plan.id) / 12)))

const publicPlans = publicPlansHandler

function shownPrices() {
  return screen.queryAllByTestId('plan-price').map((price) => price.textContent)
}

async function renderWithPrices() {
  render(<Pricing />)
  await screen.findAllByTestId('plan-price')
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
})

describe('Pricing', () => {
  it('names the Seller, Marketer and Complete plans and says who each is for', () => {
    server.use(publicPlans())
    render(<Pricing />)
    for (const plan of plans) {
      expect(screen.getByRole('heading', { name: plan.name })).toBeInTheDocument()
      expect(screen.getByText(plan.bestFor)).toBeInTheDocument()
    }
    expect(plans.map((plan) => plan.name)).toEqual(['Marketer', 'Seller', 'Complete'])
  })

  it('shows placeholders until the prices arrive, then the prices from the API', async () => {
    mockReducedMotion(false)
    server.use(publicPlans())
    render(<Pricing />)

    // First render (and the prerendered page): no numbers, a note instead, and no saving promise.
    expect(shownPrices()).toEqual([])
    expect(screen.getAllByTestId('plan-price-placeholder')).toHaveLength(plans.length)
    expect(screen.getAllByText('Price shown after sign-up')).toHaveLength(plans.length)
    expect(screen.getByRole('button', { name: 'Annual' })).toBeInTheDocument()

    await screen.findAllByTestId('plan-price')
    expect(shownPrices()).toEqual(annualPerMonth)
    expect(screen.queryByTestId('plan-price-placeholder')).not.toBeInTheDocument()
    expect(
      screen.getByText(`Billed ${formatINR(annual('complete'))} yearly by auto-pay. The 50% first-month discount is for monthly plans.`),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Annual · Save 20%' })).toBeInTheDocument()
  })

  it('checks the prices again when the visitor comes back to the tab', async () => {
    mockReducedMotion(true)
    server.use(publicPlans())
    await renderWithPrices()
    expect(shownPrices()).toContain(formatINR(Math.round(annual('complete') / 12)))

    server.use(publicPlans({ complete: { monthly_price_paise: 2499_00, annual_price_paise: 23990_00 } }))
    const now = Date.now()
    vi.spyOn(Date, 'now').mockReturnValue(now + 31_000)
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'))
    })

    await vi.waitFor(() => expect(shownPrices()).toContain(formatINR(Math.round(23990 / 12))))
  })

  it('keeps the placeholders when the prices cannot be loaded', async () => {
    mockReducedMotion(false)
    const requested = vi.fn()
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), ({ request }) => {
        requested(request.credentials, request.headers.get('Authorization'))
        return HttpResponse.json({ error: { code: 'upstream_unavailable', message: 'Down', details: null } }, { status: 503 })
      }),
    )
    render(<Pricing />)

    await vi.waitFor(() => expect(requested).toHaveBeenCalled())
    // Public data: no cookies and no auth header.
    expect(requested).toHaveBeenCalledWith('omit', null)
    await act(async () => {})
    expect(shownPrices()).toEqual([])
    expect(screen.getAllByText('Price shown after sign-up')).toHaveLength(plans.length)
    expect(screen.getByRole('button', { name: 'Annual' })).toBeInTheDocument()
  })

  it('says when one billing period of a plan is not available', async () => {
    mockReducedMotion(true)
    server.use(publicPlans({ complete: { annual_price_paise: null } }))
    await renderWithPrices()

    expect(shownPrices()).toEqual(annualPerMonth.slice(0, 2))
    expect(screen.getByText('Not available with annual billing')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))
    expect(shownPrices()).toEqual(monthlyPrices)
  })

  it('uses the fetched GST rate in the description', async () => {
    mockReducedMotion(false)
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => HttpResponse.json({ gst_rate_percent: 18, plans: [] })),
    )
    render(<Pricing />)
    expect(await screen.findByText(/exclude 18% GST/)).toBeInTheDocument()
  })

  it('states 0% markup, then shows Meta’s current rates from the same response', async () => {
    mockReducedMotion(true)
    server.use(publicPlans())
    render(<Pricing />)

    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('0% markup on Meta’s fees')
    expect(screen.getAllByText(/adds 0% markup on Meta’s message charges and no extra per-message or wallet fees/).length).toBeGreaterThan(0)
    expect(screen.getByText(/replies inside the 24-hour customer service window are free for the first 1,000/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Estimate your monthly cost' })).toHaveAttribute('href', site.links.pricingCalculator)

    expect(await screen.findByText(/marketing ₹0\.8631, utility ₹0\.115, authentication ₹0\.115/)).toBeInTheDocument()
    expect(screen.getByText(/the first 1,000 per number each month are free, then ₹0\.115 each/)).toBeInTheDocument()
  })

  it('shares one request with the cost estimate section', async () => {
    mockReducedMotion(true)
    const requests = vi.fn()
    server.use(publicPlans({}, { onRequest: requests }))
    render(
      <>
        <Pricing />
        <CostCalculator />
      </>,
    )
    await screen.findAllByTestId('plan-price')
    await screen.findByTestId('cost-total')
    expect(requests).toHaveBeenCalledTimes(1)
  })

  it('rolls to the exact prices when the billing period changes', async () => {
    mockReducedMotion(false)
    server.use(publicPlans())
    await renderWithPrices()
    expect(shownPrices()).toEqual(annualPerMonth)

    vi.useFakeTimers()
    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))
    act(() => vi.advanceTimersByTime(100))
    // Mid-roll the figure is on its way, and screen readers already have the settled price.
    expect(shownPrices()).not.toEqual(monthlyPrices)
    for (const price of monthlyPrices) expect(screen.getByText(price)).toHaveClass('sr-only')

    act(() => vi.advanceTimersByTime(1000))
    expect(shownPrices()).toEqual(monthlyPrices)

    fireEvent.click(screen.getByRole('button', { name: /Annual/ }))
    act(() => vi.advanceTimersByTime(1000))
    expect(shownPrices()).toEqual(annualPerMonth)
  })

  it('jumps straight to the new price with reduced motion', async () => {
    mockReducedMotion(true)
    server.use(publicPlans())
    await renderWithPrices()

    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))
    expect(shownPrices()).toEqual(monthlyPrices)
  })

  it('keeps tabular figures off the rupee sign and commas so "₹2,083" has no gaps', async () => {
    mockReducedMotion(false)
    server.use(publicPlans())
    await renderWithPrices()

    for (const price of screen.getAllByTestId('plan-price')) {
      for (const run of price.querySelectorAll('span')) {
        expect(run.classList.contains('tabular-nums')).toBe(/^\d+$/.test(run.textContent ?? ''))
      }
    }
  })

  it('offers plan buttons for the phone swipe row', () => {
    mockReducedMotion(false)
    render(<Pricing />)

    const pager = screen.getByRole('group', { name: 'Show plan' })
    const recommended = plans.find((plan) => plan.recommended)!
    expect(pager.querySelector('[aria-current="true"]')).toHaveTextContent(recommended.name)
  })

  it('uses a magnetic CTA for the recommended plan', () => {
    mockReducedMotion(false)
    render(<Pricing />)

    const ctas = screen.getAllByRole('link', { name: 'Start your trial' })
    expect(ctas).toHaveLength(plans.length)
    const recommended = plans.findIndex((plan) => plan.recommended)
    expect(ctas[recommended].parentElement).toHaveClass('magnetic')
  })
})

describe('Pricing: the paid trial', () => {
  const panel = () => screen.getByTestId('trial-terms')
  const NUMBERS_FREE_STEPS = ['A paid trial', 'A lower first month', 'Then the normal price', 'Annual plans']

  function expectNoNumbers() {
    const text = panel().textContent ?? ''
    for (const title of NUMBERS_FREE_STEPS) expect(text).toContain(title)
    expect(text).toContain('during the trial or shortly after it')
    expect(text).not.toMatch(/₹|\d+%|\d+-day/)
  }

  function expectNeverFree() {
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/free trial|no card|card required|\d+-day free/i)
  }

  it('explains the trial without numbers first, then with the trial terms from the same response', async () => {
    mockReducedMotion(true)
    const requests = vi.fn()
    server.use(publicPlans({}, { onRequest: requests }))
    render(<Pricing />)

    // First render (and the prerendered page): the same steps with no price, days or percent.
    expectNoNumbers()
    expectNeverFree()

    expect(await within(panel()).findByText('14-day trial for ₹99')).toBeInTheDocument()
    expect(within(panel()).getByText('50% off your first month')).toBeInTheDocument()
    expect(panel()).toHaveTextContent('Subscribe monthly to any plan during the trial or within 7 days after it.')
    expect(panel()).toHaveTextContent('Nothing is charged automatically when the trial ends.')
    expect(panel()).toHaveTextContent('your plan’s monthly price, charged by auto-pay')
    expect(panel()).toHaveTextContent('Charged yearly by auto-pay at the normal price.')
    expect(screen.getByText(/Start with a paid trial of Complete, with no automatic charge after it\./)).toBeInTheDocument()
    expectNeverFree()
    // Plans and trial come from one request.
    expect(requests).toHaveBeenCalledTimes(1)
  })

  it('keeps the copy without numbers when the trial is not on sale', async () => {
    mockReducedMotion(true)
    server.use(publicPlans({}, { trial: null }))
    await renderWithPrices()
    expectNoNumbers()
    expectNeverFree()
  })

  it('ignores malformed trial terms rather than showing wrong numbers', async () => {
    mockReducedMotion(true)
    server.use(publicPlans({}, { trial: { price_paise: 9900, days: 14, first_month_discount_percent: 'half' } }))
    await renderWithPrices()
    expectNoNumbers()
  })

  it('keeps the copy without numbers when the request fails', async () => {
    mockReducedMotion(true)
    const requested = vi.fn()
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => {
        requested()
        return HttpResponse.error()
      }),
    )
    render(<Pricing />)
    await vi.waitFor(() => expect(requested).toHaveBeenCalled())
    await act(async () => {})
    expectNoNumbers()
    expectNeverFree()
  })

  it('adds "plus GST" to the trial price only when GST is charged, and handles an offer only during the trial', async () => {
    mockReducedMotion(true)
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () =>
        HttpResponse.json({ ...publicPlansBody({}, undefined, { ...fixtureTrial, offer_days_after_trial: 0 }), gst_rate_percent: 18 }),
      ),
    )
    render(<Pricing />)
    expect(await within(panel()).findByText('14-day trial for ₹99 plus GST')).toBeInTheDocument()
    expect(panel()).toHaveTextContent('Subscribe monthly to any plan during the trial. You pay')
  })
})

describe('Pricing: the first-month offer on the plan cards', () => {
  const notes = () => screen.getAllByTestId('plan-note').map((note) => note.textContent)

  it('shows the discounted first month, then the full monthly price by auto-pay', async () => {
    mockReducedMotion(true)
    server.use(publicPlans())
    await renderWithPrices()
    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))

    // Marketer ₹999, Seller ₹1,499, Complete ₹1,999 a month at 50% off the first month.
    expect(notes()).toEqual([
      'First month ₹499.50 after the trial, then ₹999/month by auto-pay',
      'First month ₹749.50 after the trial, then ₹1,499/month by auto-pay',
      'First month ₹999.50 after the trial, then ₹1,999/month by auto-pay',
    ])
    expect(document.body.textContent).not.toMatch(/free trial|no card/i)
  })

  it('says on the annual view (where the section opens) that the discount is for monthly plans', async () => {
    mockReducedMotion(true)
    server.use(publicPlans())
    await renderWithPrices()

    expect(screen.getByRole('button', { name: /Annual/ })).toHaveAttribute('aria-pressed', 'true')
    expect(notes()).toEqual(
      plans.map(
        (plan) =>
          `Billed ${formatINR(fixtureAnnual[plan.id])} yearly by auto-pay. The 50% first-month discount is for monthly plans.`,
      ),
    )
  })

  it('adds "plus GST" to the offer only when GST is charged', async () => {
    mockReducedMotion(true)
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () =>
        HttpResponse.json({ ...publicPlansBody(), gst_rate_percent: 18 }),
      ),
    )
    await renderWithPrices()
    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))
    expect(notes()[2]).toBe('First month ₹999.50 after the trial, then ₹1,999/month by auto-pay, plus GST')
  })

  it('bills without an offer when the trial is off sale or the prices are still loading', async () => {
    mockReducedMotion(true)
    server.use(publicPlans({}, { trial: null }))
    render(<Pricing />)
    expect(notes()).toEqual(plans.map(() => 'Price shown after sign-up'))

    await screen.findAllByTestId('plan-price')
    expect(notes()).toEqual(plans.map((plan) => `Billed ${formatINR(fixtureAnnual[plan.id])} yearly by auto-pay`))
    fireEvent.click(screen.getByRole('button', { name: 'Monthly' }))
    expect(notes()).toEqual(plans.map(() => 'Billed monthly by auto-pay'))
  })
})

describe('first-month offer amounts', () => {
  const trial = { price: 99, days: 14, firstMonthDiscountPercent: 50, offerDaysAfterTrial: 7 }

  it('rounds the discount half up to the paisa, like the backend', () => {
    expect(firstMonthSubtotalPaise(199_900, 50)).toBe(99_950)
    // 99,901 × 50% = 49,950.5 paise off, rounded up to 49,951: ₹499.50 left (flooring would leave ₹499.51).
    expect(firstMonthSubtotalPaise(99_901, 50)).toBe(49_950)
    // 1,499 × 33% = 494.67 → 495 off.
    expect(firstMonthSubtotalPaise(1_499, 33)).toBe(1_004)
    expect(firstMonthSubtotalPaise(100_000, 90)).toBe(10_000)
  })

  it('shows no offer below ₹1, and paise only when there are any', () => {
    expect(monthlyPlanNote(1.5, trial, 0)).toBe('Billed monthly by auto-pay')
    expect(monthlyPlanNote(2, trial, 0)).toBe('First month ₹1 after the trial, then ₹2/month by auto-pay')
    expect(monthlyPlanNote(999.01, trial, 0)).toBe('First month ₹499.50 after the trial, then ₹999.01/month by auto-pay')
    expect(monthlyPlanNote(999, null, 18)).toBe('Billed monthly by auto-pay')
    expect(annualPlanNote(9590, null)).toBe('Billed ₹9,590 yearly by auto-pay')
  })
})

describe('pricing source', () => {
  it('reads VITE_PRICING_API_URL, else the API in live mode, else nothing in mock mode', () => {
    expect(publicPlansUrl()).toBe('http://localhost:3000/api/v1/billing/public-plans/')

    vi.stubEnv('VITE_PRICING_API_URL', 'https://app.upchatz.com/')
    expect(publicPlansUrl()).toBe('https://app.upchatz.com/api/v1/billing/public-plans/')

    vi.stubEnv('VITE_PRICING_API_URL', '')
    vi.stubEnv('VITE_API_MODE', 'mock')
    expect(publicPlansUrl()).toBeNull()
  })

  it('advertises the largest annual saving across the plans, rounded down', () => {
    const plan = (monthly: number | null, annual: number | null) => ({ monthly, annual, numbers: 1, features: [] })
    // The real catalogue: 14,390 / 9,590 / 19,190 a year against 1,499 / 999 / 1,999 a month is 20% off.
    expect(annualSavingPercent(parsePublicPlans(publicPlansBody()).byPlan)).toBe(20)
    expect(annualSavingPercent({ a: plan(1000, 12000 * 0.8) })).toBe(20)
    expect(annualSavingPercent({ a: plan(1000, 9500), b: plan(1000, 10790) })).toBe(20)
    expect(annualSavingPercent({ a: plan(1000, 12000) })).toBeNull()
    expect(annualSavingPercent({ a: plan(1000, null), b: plan(null, 9000) })).toBeNull()
    expect(annualSavingPercent(undefined)).toBeNull()
  })

  it('reads Meta’s rates defensively', () => {
    expect(parsePublicPlans(publicPlansBody()).metaRates).toEqual({
      marketing: 0.8631,
      utility: 0.115,
      authentication: 0.115,
      service: 0.115,
      freeServicePerNumber: 1000,
      asOf: '2026-10-01',
    })
    expect(parsePublicPlans(publicPlansBody({}, null)).metaRates).toBeNull()
    expect(parsePublicPlans(publicPlansBody({}, { marketing: 'abc' })).metaRates).toBeNull()
    const seller = parsePublicPlans(publicPlansBody()).byPlan.seller
    expect(seller).toEqual({ monthly: 1499, annual: 14390, numbers: 1, features: ['commerce', 'analytics'] })
  })

  it('reads the trial terms defensively', () => {
    expect(parsePublicPlans(publicPlansBody()).trial).toEqual({
      price: 99,
      days: 14,
      firstMonthDiscountPercent: 50,
      offerDaysAfterTrial: 7,
    })
    // Off sale, absent (an older backend) or malformed: no numbers rather than wrong ones.
    expect(parsePublicPlans(publicPlansBody({}, undefined, null)).trial).toBeNull()
    expect(parsePublicPlans({ plans: [] }).trial).toBeNull()
    expect(parseTrial({ ...fixtureTrial, price_paise: 0 })).toBeNull()
    expect(parseTrial({ ...fixtureTrial, days: 0 })).toBeNull()
    expect(parseTrial({ ...fixtureTrial, days: 1.5 })).toBeNull()
    expect(parseTrial({ ...fixtureTrial, first_month_discount_percent: 100 })).toBeNull()
    expect(parseTrial({ ...fixtureTrial, offer_days_after_trial: -1 })).toBeNull()
    expect(parseTrial({ ...fixtureTrial, offer_days_after_trial: 0 })?.offerDaysAfterTrial).toBe(0)
  })
})
