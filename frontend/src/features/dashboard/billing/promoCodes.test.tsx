import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Schemas } from '../../../api/types'
import { server } from '../../../mocks/node'
import { mockPlanById } from '../../../mocks/plans'
import { ids } from '../../../mocks/seed'
import { apiUrl, errorResponse, http, issueAccessToken } from '../../../mocks/utils'
import { CheckoutDismissed } from '../../../lib/integrations/razorpay'
import { renderDashboard, signIn } from '../../../test/render'
import { MOCK_PROMO_CODES, setMockCheckoutProvider, setMockPromoCode } from './mocks'

const openRazorpay = vi.fn()
vi.mock('../../../lib/integrations/razorpay', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/razorpay')>()
  return {
    ...actual,
    openRazorpayCheckout: async (session: Schemas['CheckoutSession']) => {
      openRazorpay(session)
      const common = { razorpay_payment_id: 'pay_test_0001', razorpay_signature: 'test_signature' }
      return session.order_id
        ? { ...common, razorpay_order_id: session.order_id }
        : { ...common, razorpay_subscription_id: session.subscription_id ?? '' }
    },
  }
})

const CHECK = '/api/v1/billing/promo-codes/check/'
const CHECKOUT = '/api/v1/billing/subscription/checkout/'
const plansPath = `/app/w/${ids.sharmaSweets}/billing/plans`
const payOnce = `${plansPath}?payment_mode=one_time`

let sent: { path: string; body: unknown }[] = []
const bodiesOf = (path: string) => sent.filter((request) => request.path === path).map((request) => request.body)

beforeEach(() => {
  sent = []
  server.events.on('request:start', ({ request }) => {
    const { pathname } = new URL(request.url)
    if (pathname !== CHECK && pathname !== CHECKOUT) return
    const copy = request.clone()
    void copy.json().then((body: unknown) => sent.push({ path: pathname, body }))
  })
})

afterEach(() => {
  server.events.removeAllListeners()
  openRazorpay.mockReset()
  setMockCheckoutProvider('razorpay')
})

/** Saves Sharma Sweets' billing details, so checkout goes straight to payment. */
async function saveProfile() {
  const response = await fetch(apiUrl('/api/v1/billing/billing-profile/'), {
    method: 'PATCH',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${issueAccessToken(ids.demoUser)}`,
      'X-Workspace-ID': ids.sharmaSweets,
    },
    body: JSON.stringify({
      legal_name: 'Sharma Sweets',
      email: 'accounts@sharmasweets.in',
      address_line1: 'Shop 12, Johari Bazar',
      city: 'Jaipur',
      state_code: '08',
      postal_code: '302003',
    }),
  })
  expect(response.status).toBe(200)
}

type User = ReturnType<typeof renderDashboard>['user']

async function applyCode(user: User, code: string) {
  await user.click(await screen.findByRole('button', { name: 'Have a promo code?' }))
  await user.type(screen.getByLabelText('Promo code'), `${code}{Enter}`)
}

const card = (name: string) => screen.getByRole('listitem', { name: `${name} plan` })
const applied = (code: string = MOCK_PROMO_CODES.allPlans) => screen.findByRole('button', { name: `Remove promo code ${code}` })

/** Overrides fields of the subscription the API returns. */
function useSubscriptionWith(changes: Partial<Schemas['Subscription']>) {
  server.use(
    http.untyped.get(apiUrl('/api/v1/billing/subscription/'), () =>
      Response.json({
        plan: mockPlanById('complete')!,
        status: 'trialing',
        interval: 'monthly',
        trial_ends_at: new Date(Date.now() + 9 * 86_400_000).toISOString(),
        current_period_start: null,
        current_period_end: null,
        cancel_at_period_end: false,
        provider: null,
        payment_mode: null,
        auto_renews: false,
        gst_rate_percent: 0,
        checkout_provider: 'razorpay',
        ...changes,
      } satisfies Schemas['Subscription']),
    ),
  )
}

describe('promo code field', () => {
  it('is offered only for paying once for a month', async () => {
    signIn()
    const { user } = renderDashboard(plansPath)

    await user.click(await screen.findByRole('radio', { name: 'Pay once' }))
    expect(screen.getByRole('button', { name: 'Have a promo code?' })).toHaveAttribute('aria-expanded', 'false')
    await user.click(screen.getByRole('radio', { name: /Annual/ }))
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Monthly' }))
    expect(screen.getByRole('button', { name: 'Have a promo code?' })).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Auto-pay' }))
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
  })

  it('is hidden from people who cannot check out', async () => {
    signIn(ids.priya)
    renderDashboard(payOnce)
    expect(await screen.findByRole('radio', { name: 'Pay once' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
  })

  it('is hidden from a workspace that renews a plan it paid for', async () => {
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing/plans?payment_mode=one_time`)
    expect(await screen.findByText('Your current plan is still active')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
  })

  it('is hidden after a paid plan ended, and when Cashfree takes the payments', async () => {
    useSubscriptionWith({ status: 'cancelled', provider: 'razorpay' })
    signIn()
    const { unmount } = renderDashboard(payOnce)
    expect(await screen.findByRole('radio', { name: 'Pay once' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
    unmount()

    useSubscriptionWith({ checkout_provider: 'cashfree' })
    renderDashboard(payOnce)
    expect(await screen.findByText(/Payments are processed by Cashfree/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
  })

  it('keeps the trial plan choosable after an abandoned auto-pay checkout, but not a paid plan whose payment is pending', async () => {
    useSubscriptionWith({ status: 'pending' })
    signIn()
    const view = renderDashboard(plansPath)
    expect(await screen.findByRole('button', { name: 'Choose Complete' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Current plan' })).not.toBeInTheDocument()
    view.unmount()

    useSubscriptionWith({ status: 'pending', provider: 'razorpay', payment_mode: 'autopay' })
    renderDashboard(plansPath)
    expect(await screen.findByRole('button', { name: 'Current plan' })).toBeDisabled()
  })

  it('stays available when an abandoned auto-pay checkout left the trial pending', async () => {
    useSubscriptionWith({ status: 'pending' })
    signIn()
    renderDashboard(payOnce)
    expect(await screen.findByRole('button', { name: 'Have a promo code?' })).toBeInTheDocument()
  })

  it('opens a labelled field, applies a trimmed code in any case, and removes it again', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)

    const toggle = await screen.findByRole('button', { name: 'Have a promo code?' })
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const input = screen.getByLabelText('Promo code')
    expect(input).toHaveFocus()
    expect(input).not.toHaveAttribute('placeholder')
    expect(input).not.toHaveAttribute('aria-invalid')
    expect(input).toHaveAccessibleDescription("For a new customer's first month, paid once.")

    await user.type(input, '  mock-all ')
    await user.click(screen.getByRole('button', { name: 'Apply' }))
    const remove = await applied()
    expect(bodiesOf(CHECK)).toEqual([{ code: 'mock-all' }])
    await waitFor(() => expect(remove).toHaveFocus())
    expect(remove.closest('[role="status"]')).toHaveTextContent('Code MOCK-ALL applied20% off one month. After that you pay the full price.')

    await user.click(remove)
    expect(screen.queryByText(/applied/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Have a promo code?' })).toHaveFocus()
    expect(within(card('Seller')).getByText('₹1,499')).toBeInTheDocument()
    expect(within(card('Seller')).queryByText(/for one month/)).not.toBeInTheDocument()
    expect(JSON.stringify({ ...window.localStorage })).not.toContain('MOCK')
  })

  it('asks for a code when the field is blank, without calling the server', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, '   ')
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a promo code.')
    expect(screen.getByLabelText('Promo code')).toHaveAttribute('aria-invalid', 'true')
    expect(bodiesOf(CHECK)).toEqual([])
  })
})

describe('prices with a promo code', () => {
  it('shows the full price struck through, the new price and what the next month costs', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()

    for (const [name, full, price] of [
      ['Marketer', '₹999', '₹799.20'],
      ['Seller', '₹1,499', '₹1,199.20'],
      ['Complete', '₹1,999', '₹1,599.20'],
    ]) {
      expect(within(card(name)).getByText(full).tagName).toBe('S')
      expect(card(name)).toHaveTextContent(`Was ${full}, now ${price} for one month`)
      expect(card(name)).toHaveTextContent(`Then ${full} a month from the next payment`)
      expect(card(name)).not.toHaveTextContent('GST')
      expect(card(name)).not.toHaveTextContent('to pay now')
    }
  })

  it('keeps the full price, with a note, on plans the code does not cover', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.sellerOnly)
    await applied(MOCK_PROMO_CODES.sellerOnly)

    expect(card('Seller')).toHaveTextContent('Was ₹1,499, now ₹1,274.15 for one month')
    expect(card('Complete')).toHaveTextContent('₹1,999 / month')
    expect(within(card('Complete')).getByText("Your promo code doesn't cover this plan.")).toBeInTheDocument()
    expect(within(card('Seller')).queryByText(/doesn't cover/)).not.toBeInTheDocument()
  })

  it('shows prices before GST and the total to pay when GST is charged, all from the API', async () => {
    useSubscriptionWith({ gst_rate_percent: 18 })
    server.use(
      http.untyped.post(apiUrl(CHECK), () =>
        Response.json({
          code: 'SAVE',
          percent_off: 10,
          interval: 'monthly',
          payment_mode: 'one_time',
          // Not 10% on purpose: the page must not work amounts out itself.
          plans: [{ plan_id: 'seller', list_price_paise: 149900, discount_paise: 14900, price_paise: 135000, amount_paise: 159301 }],
        } satisfies Schemas['PromoCodeQuote']),
      ),
    )
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, 'save')
    await applied('SAVE')

    expect(card('Seller')).toHaveTextContent('Was ₹1,499, now ₹1,350 for one month')
    expect(within(card('Seller')).getByText('+ 18% GST · ₹1,593.01 to pay now')).toBeInTheDocument()
    expect(within(card('Seller')).getByText('Then ₹1,499 + 18% GST a month from the next payment')).toBeInTheDocument()
    expect(card('Complete')).toHaveTextContent('₹1,999 / month+ 18% GST')
  })

  it('keeps the code but shows full prices for auto-pay and annual, then discounts again', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()

    const note = /It only works when you pay once for a month, so the prices below are full prices/
    await user.click(screen.getByRole('radio', { name: 'Auto-pay' }))
    expect(screen.getByText(note).closest('[role="status"]')).toHaveTextContent("Code MOCK-ALL isn't used here")
    expect(card('Seller')).toHaveTextContent('₹1,499 / month')
    expect(card('Seller')).not.toHaveTextContent('for one month')

    await user.click(screen.getByRole('radio', { name: 'Pay once' }))
    expect(card('Seller')).toHaveTextContent('now ₹1,199.20 for one month')
    await user.click(screen.getByRole('radio', { name: /Annual/ }))
    expect(screen.getByText(note)).toBeInTheDocument()
    expect(card('Seller')).toHaveTextContent('₹14,390 / year')

    await user.click(screen.getByRole('radio', { name: 'Monthly' }))
    expect(screen.queryByText(note)).not.toBeInTheDocument()
    expect(card('Seller')).toHaveTextContent('now ₹1,199.20 for one month')
    expect(bodiesOf(CHECK)).toHaveLength(1)
  })
})

describe('checkout with a promo code', () => {
  it('sends the code, charges the discounted amount, and is gone once paid', async () => {
    signIn()
    await saveProfile()
    const { user, router } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))

    expect(await screen.findByText("You're on the Seller plan")).toBeInTheDocument()
    expect(bodiesOf(CHECKOUT)).toEqual([{ plan_id: 'seller', interval: 'monthly', payment_mode: 'one_time', promo_code: 'MOCK-ALL' }])
    expect(openRazorpay).toHaveBeenCalledWith(expect.objectContaining({ amount_paise: 119920 }))
    // The invoice names the code; nothing else on the billing page shows a discounted price.
    expect((await screen.findAllByText(/MOCK-ALL/))[0].closest('p')).toHaveTextContent('Code MOCK-ALL: ₹299.80 off')
    expect(screen.getAllByText('₹1,199.20').length).toBeGreaterThan(0)

    // Renewing costs the full price and sends no code.
    await router.navigate(payOnce)
    const renew = await screen.findByRole('button', { name: 'Renew Seller' })
    expect(screen.queryByRole('button', { name: 'Have a promo code?' })).not.toBeInTheDocument()
    expect(card('Seller')).toHaveTextContent('₹1,499 / month')
    await user.click(renew)
    expect(await screen.findByText(/^Your Seller plan is paid until/)).toBeInTheDocument()
    expect(bodiesOf(CHECKOUT)[1]).toEqual({ plan_id: 'seller', interval: 'monthly', payment_mode: 'one_time' })
    expect(openRazorpay).toHaveBeenLastCalledWith(expect.objectContaining({ amount_paise: 149900 }))
  })

  it.each([
    ['a plan the code does not cover', [], 'Complete', { plan_id: 'complete', interval: 'monthly', payment_mode: 'one_time' }],
    ['auto-pay', ['Auto-pay'], 'Seller', { plan_id: 'seller', interval: 'monthly', payment_mode: 'autopay' }],
    ['a year', [/Annual/], 'Seller', { plan_id: 'seller', interval: 'annual', payment_mode: 'one_time' }],
  ])('sends no code for %s', async (_case, radios, plan, body) => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.sellerOnly)
    await applied(MOCK_PROMO_CODES.sellerOnly)
    for (const name of radios) await user.click(screen.getByRole('radio', { name }))
    await user.click(screen.getByRole('button', { name: `Choose ${plan}` }))
    await waitFor(() => expect(bodiesOf(CHECKOUT)).toEqual([body]))
  })

  it('leaves the request as it was when no code is used', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await user.click(await screen.findByRole('button', { name: 'Choose Seller' }))
    await waitFor(() => expect(bodiesOf(CHECKOUT)).toEqual([{ plan_id: 'seller', interval: 'monthly', payment_mode: 'one_time' }]))
    expect(bodiesOf(CHECK)).toEqual([])
  })

  it('carries the code through the billing details form and checks it again', async () => {
    signIn()
    const { user, router } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Billing details' })).toBeInTheDocument()
    expect(router.state.location.search).not.toContain('MOCK')
    await user.type(await screen.findByLabelText(/^Legal name/), 'Sharma Sweets')
    await user.type(screen.getByLabelText(/^Address line 1/), 'Johari Bazar')
    await user.type(screen.getByLabelText(/^City/), 'Jaipur')
    await user.selectOptions(screen.getByLabelText(/^State/), '08')
    await user.type(screen.getByLabelText(/^PIN code/), '302003')
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))

    expect(
      await screen.findByText('Continue to pay ₹1,199.20 for one month of the Seller plan with your promo code.'),
    ).toBeInTheDocument()
    expect(bodiesOf(CHECK)).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Continue to payment' }))
    await waitFor(() => expect(openRazorpay).toHaveBeenCalledWith(expect.objectContaining({ amount_paise: 119920 })))
  }, 30_000)

  it('keeps the code when the payment window is closed', async () => {
    openRazorpay.mockImplementationOnce(() => {
      throw new CheckoutDismissed()
    })
    signIn()
    await saveProfile()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByText('Payment not completed')).toBeInTheDocument()
    expect(card('Seller')).toHaveTextContent('now ₹1,199.20 for one month')
  })

  it('goes back to full prices when the code expired meanwhile, and pays nothing until asked again', async () => {
    signIn()
    await saveProfile()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    setMockPromoCode(MOCK_PROMO_CODES.allPlans, { validUntil: new Date(Date.now() - 1000).toISOString() })
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "This code has expired. You haven't been charged, and the prices below are full prices again.",
    )
    const input = screen.getByLabelText('Promo code')
    expect(input).toHaveValue('MOCK-ALL')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    await waitFor(() => expect(input).toHaveFocus())
    expect(card('Seller')).toHaveTextContent('₹1,499 / month')
    expect(openRazorpay).not.toHaveBeenCalled()
    expect(bodiesOf(CHECKOUT)).toHaveLength(1)

    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByText("You're on the Seller plan")).toBeInTheDocument()
    expect(bodiesOf(CHECKOUT)[1]).toEqual({ plan_id: 'seller', interval: 'monthly', payment_mode: 'one_time' })
  })

  it.each([
    ['promo_code_used_up', 'This code has reached its limit and can no longer be used.'],
    ['promo_code_wrong_plan', "This code doesn't work for the Seller plan."],
  ])('explains %s from checkout by the field', async (code, text) => {
    server.use(http.untyped.post(apiUrl(CHECKOUT), () => errorResponse(409, code, 'server text')))
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.queryByText("Payment didn't go through")).not.toBeInTheDocument()
  })

  it('shows the active plan when an earlier payment had gone through', async () => {
    signIn()
    const { user, router } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    server.use(http.untyped.post(apiUrl(CHECKOUT), () => errorResponse(409, 'already_paid', 'Already paid.')))
    useSubscriptionWith({
      plan: mockPlanById('seller')!,
      status: 'active',
      provider: 'razorpay',
      payment_mode: 'one_time',
      current_period_start: new Date().toISOString(),
      current_period_end: new Date(Date.now() + 30 * 86_400_000).toISOString(),
    })
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))

    expect(await screen.findByText('Your earlier payment went through')).toBeInTheDocument()
    expect(screen.getByText("Your Seller plan is active. You don't need to pay again.")).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/app/w/${ids.sharmaSweets}/billing`)
    expect(await screen.findByText('Razorpay, paid once')).toBeInTheDocument()
    expect(openRazorpay).not.toHaveBeenCalled()
  })

  it('asks to wait a minute when checkout is throttled, keeping the code', async () => {
    server.use(http.untyped.post(apiUrl(CHECKOUT), () => errorResponse(429, 'throttled', 'Request was throttled.')))
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByText("Please try again in a minute. You haven't been charged.")).toBeInTheDocument()
    expect(card('Seller')).toHaveTextContent('now ₹1,199.20 for one month')
  })

  it('stops once when a typed code was not applied, then pays the full price', async () => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await user.click(await screen.findByRole('button', { name: 'Have a promo code?' }))
    await user.type(screen.getByLabelText('Promo code'), 'MOCK-ALL')
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("This code isn't applied yet.")
    expect(bodiesOf(CHECKOUT)).toEqual([])

    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    await waitFor(() => expect(bodiesOf(CHECKOUT)).toEqual([{ plan_id: 'seller', interval: 'monthly', payment_mode: 'one_time' }]))
  })
})

describe('refused promo codes', () => {
  it.each([
    [409, 'promo_code_invalid', "This code isn't valid."],
    [409, 'promo_code_not_applicable', 'Promo codes only work when you pay once for a month.'],
    [409, 'promo_code_expired', 'This code has expired.'],
    [409, 'promo_code_already_used', 'This workspace has already used a promo code. Each workspace can use only one.'],
    [409, 'promo_code_new_customers_only', "Promo codes are only for a workspace's first payment, and this workspace has paid before."],
    [409, 'promo_code_used_up', 'This code has reached its limit and can no longer be used.'],
    [409, 'promo_code_wrong_plan', "This code doesn't work for any plan you can buy right now."],
    [400, 'invalid', "This code isn't valid."],
    [429, 'throttled', 'Too many tries. Please try again in a minute.'],
  ])('explains %i %s by the field', async (status, code, text) => {
    server.use(http.untyped.post(apiUrl(CHECK), () => errorResponse(status, code, 'server text')))
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, 'ANY')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(new RegExp(`^${text.replace(/[.?]/g, '\\$&')}$`))
    const input = screen.getByLabelText('Promo code')
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(input).toHaveAccessibleDescription(expect.stringContaining(text))
    await waitFor(() => expect(input).toHaveFocus())
    expect(card('Seller')).toHaveTextContent('₹1,499 / month')

    // Typing again clears the message.
    await user.type(input, 'X')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(input).not.toHaveAttribute('aria-invalid')
  })

  it.each([
    ['NOPE', "This code isn't valid."],
    [MOCK_PROMO_CODES.expired, 'This code has expired.'],
    [MOCK_PROMO_CODES.usedUp, 'This code has reached its limit and can no longer be used.'],
  ])('answers the mock code %s like the API', async (code, text) => {
    signIn()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, code)
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })

  it('refuses a code from a workspace that paid before or already used one (mock API)', async () => {
    const check = async (workspaceId: string, userId: string) => {
      const response = await fetch(apiUrl(CHECK), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${issueAccessToken(userId)}`, 'X-Workspace-ID': workspaceId },
        body: JSON.stringify({ code: MOCK_PROMO_CODES.allPlans }),
      })
      return ((await response.json()) as { error?: { code: string } }).error?.code
    }
    expect(await check(ids.kaveriClinic, ids.farhan)).toBe('promo_code_new_customers_only')

    signIn()
    await saveProfile()
    const { user } = renderDashboard(payOnce)
    await applyCode(user, MOCK_PROMO_CODES.allPlans)
    await applied()
    await user.click(screen.getByRole('button', { name: 'Choose Seller' }))
    expect(await screen.findByText("You're on the Seller plan")).toBeInTheDocument()
    expect(await check(ids.sharmaSweets, ids.demoUser)).toBe('promo_code_already_used')
  })
})
