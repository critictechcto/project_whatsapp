import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Schemas } from '../../../api/types'
import { plans } from '../../../config/site'
import { formatDate } from '../../../lib/datetime'
import { server } from '../../../mocks/node'
import { daysAgo, ids } from '../../../mocks/seed'
import { apiUrl, errorResponse, http } from '../../../mocks/utils'
import { fill, findDialog, renderDashboard, signIn } from '../../../test/render'
import { setMockWorkspaceGoals } from '../onboarding/mocks'
import { setMockCheckoutProvider, setMockPlan } from './mocks'

// Tests run in live API mode; pay instantly instead of loading Razorpay or Cashfree Checkout.
vi.mock('../../../lib/integrations/razorpay', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/razorpay')>()
  return {
    ...actual,
    openRazorpayCheckout: async (session: { subscription_id: string | null; order_id: string | null }) => {
      razorpayOpened(session)
      const common = { razorpay_payment_id: 'pay_test_0001', razorpay_signature: 'test_signature' }
      return session.order_id
        ? { ...common, razorpay_order_id: session.order_id }
        : { ...common, razorpay_subscription_id: session.subscription_id ?? '' }
    },
  }
})

const razorpayOpened = vi.fn()
const cashfreeOpened = vi.fn()
vi.mock('../../../lib/integrations/cashfree', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/cashfree')>()
  return {
    ...actual,
    openCashfreeCheckout: async (session: unknown) => {
      cashfreeOpened(session)
      return 'finished'
    },
  }
})

afterEach(() => {
  vi.useRealTimers()
  cashfreeOpened.mockReset()
  razorpayOpened.mockReset()
  setMockCheckoutProvider('razorpay')
})

async function fillSharmaProfile(user: Awaited<ReturnType<typeof renderDashboard>>['user']) {
  await fill(user, await screen.findByLabelText(/^Legal name/), 'Sharma Sweets Private Limited')
  await user.type(screen.getByLabelText(/^GSTIN/), '08aabcs1429b1zx')
  expect(screen.getByLabelText(/^State/)).toHaveValue('08')
  const email = screen.getByLabelText(/^Invoice email/)
  await user.clear(email)
  await fill(user, email, 'accounts@sharmasweets.in')
  await fill(user, screen.getByLabelText(/^Address line 1/), 'Shop 12, Johari Bazar')
  await user.type(screen.getByLabelText(/^City/), 'Jaipur')
  await user.type(screen.getByLabelText(/^PIN code/), '302003')
}

const kaveriPeriodEnd = () => daysAgo(-325)

describe('billing', () => {
  it('pays by auto-pay, collects billing details without a phone, and waits for the subscription to activate', async () => {
    signIn()
    const { user, router } = renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans`)

    expect(await screen.findByText(/Plans are charged by auto-pay \(UPI AutoPay or card\) each month or year until you cancel/)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Choose Complete' }))

    // billing_profile_required → billing details form
    expect(await screen.findByRole('heading', { level: 1, name: 'Billing details' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/app/w/${ids.sharmaSweets}/billing/profile`)
    expect(new URLSearchParams(router.state.location.search).get('next')).toBe('plans')

    // Razorpay doesn't need a phone number.
    expect(await screen.findByText('For payment receipts.')).toBeInTheDocument()
    expect(screen.queryByText(/Cashfree/)).not.toBeInTheDocument()
    await fillSharmaProfile(user)
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))

    // Back on plans with a resume prompt, then the terms before Razorpay opens
    await user.click(await screen.findByRole('button', { name: 'Continue to payment' }))
    const terms = await findDialog({ name: 'Confirm your Complete plan' })
    expect(razorpayOpened).not.toHaveBeenCalled()
    await user.click(within(terms).getByRole('button', { name: 'Pay ₹1,999.00 and approve auto-pay' }))

    // Verified, but Razorpay hasn't confirmed the charge yet
    expect(await screen.findByRole('heading', { level: 1, name: 'Billing' })).toBeInTheDocument()
    expect(await screen.findByText('Confirming your payment…')).toBeInTheDocument()
    expect(cashfreeOpened).not.toHaveBeenCalled()
    expect(razorpayOpened).toHaveBeenCalledWith(
      expect.objectContaining({ provider: 'razorpay', payment_mode: 'autopay', subscription_id: expect.stringMatching(/^sub_/), order_id: null }),
    )
    expect(screen.getByText('Not added')).toBeInTheDocument()

    // Move the clock past the (mock) confirmation time; the page's subscription poll picks it up.
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.now() + 10_000)

    await waitFor(() => expect(screen.queryByText('Confirming your payment…')).not.toBeInTheDocument(), { timeout: 8000 })
    expect(await screen.findByText(/Renews automatically on/)).toBeInTheDocument()
    expect(screen.getByText('Razorpay, auto-pay')).toBeInTheDocument()
    expect(screen.getAllByText('Active').length).toBeGreaterThan(0)
  }, 30_000)

  it('starts a new auto-pay plan when a prepaid plan ends, with the UPI limit from the amount', async () => {
    signIn(ids.farhan)
    const { user } = renderDashboard(`/app/w/${ids.kaveriClinic}/billing/plans?interval=annual`)

    const periodEnd = formatDate(kaveriPeriodEnd(), 'Asia/Kolkata')
    expect(await screen.findByText(`Your current plan runs until ${periodEnd}`)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Choose Complete' }))

    const dialog = await findDialog({ name: 'Confirm your Complete plan' })
    expect(within(dialog).getByText('Nothing today')).toBeInTheDocument()
    expect(within(dialog).getByText(`₹19,190.00 on ${periodEnd}`)).toBeInTheDocument()
    expect(within(dialog).getByText('₹19,190.00 every year by auto-pay')).toBeInTheDocument()
    expect(within(dialog).getByText(/above ₹15,000, so UPI AutoPay can't be used/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Not now' }))
    expect(razorpayOpened).not.toHaveBeenCalled()
  })

  it('requires a valid phone, pays with Cashfree and activates the plan at once', async () => {
    setMockCheckoutProvider('cashfree')
    signIn()
    const { user, router } = renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans`)

    expect(await screen.findByText(/Payments are processed by Cashfree\. You pay for a month or a year at a time/)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Choose Complete' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Billing details' })).toBeInTheDocument()
    expect(await screen.findByText('Cashfree needs a phone number for payment receipts.')).toBeInTheDocument()
    await fill(user, await screen.findByLabelText(/^Legal name/), 'Sharma Sweets')
    const email = screen.getByLabelText(/^Invoice email/)
    await user.clear(email)
    await fill(user, email, 'accounts@sharmasweets.in')
    await fill(user, screen.getByLabelText(/^Address line 1/), 'Shop 12, Johari Bazar')
    await user.type(screen.getByLabelText(/^City/), 'Jaipur')
    await user.selectOptions(screen.getByLabelText(/^State/), '08')
    await user.type(screen.getByLabelText(/^PIN code/), '302003')

    // Missing, then malformed, phone numbers are caught before saving.
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByText('Enter a phone number.')).toBeInTheDocument()
    const phone = screen.getByLabelText(/^Phone/)
    await user.type(phone, '12345')
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByText(/Enter a 10-digit mobile number/)).toBeInTheDocument()
    expect(phone).toHaveAttribute('aria-invalid', 'true')
    await user.clear(phone)
    await user.type(phone, '98290 12345')
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))

    await user.click(await screen.findByRole('button', { name: 'Continue to payment' }))

    expect(await screen.findByText("You're on the Complete plan")).toBeInTheDocument()
    expect(cashfreeOpened).toHaveBeenCalledWith(
      expect.objectContaining({ provider: 'cashfree', mode: 'sandbox', order_id: expect.stringMatching(/^upc_/) }),
    )
    expect(router.state.location.pathname).toBe(`/app/w/${ids.sharmaSweets}/billing`)
    expect(await screen.findByText(/^Paid until .*Nothing is charged automatically/)).toBeInTheDocument()
    expect(screen.queryByText(/Renews automatically/)).not.toBeInTheDocument()
    expect(screen.getAllByText('Active').length).toBeGreaterThan(0)
    expect(screen.getByText('+919829012345')).toBeInTheDocument()
  }, 30_000)

  it("tells the owner they weren't charged when the Cashfree payment wasn't completed", async () => {
    server.use(
      http.untyped.post(apiUrl('/api/v1/billing/subscription/verify/'), () =>
        errorResponse(409, 'payment_not_completed', "The payment wasn't completed. You haven't been charged."),
      ),
    )
    setMockCheckoutProvider('cashfree')
    setMockPlan(ids.kaveriClinic, 'seller')
    signIn(ids.farhan)
    const { user, router } = renderDashboard(`/app/w/${ids.kaveriClinic}/billing/plans`)

    expect(await screen.findByText(/^Your current plan runs until/)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Choose Complete' }))

    expect(await screen.findByText('Payment not completed')).toBeInTheDocument()
    expect(screen.getByText("You haven't been charged.")).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/app/w/${ids.kaveriClinic}/billing/plans`)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Choose Complete' })).toBeEnabled())
    // The prepaid plan is still current and can be renewed from here.
    expect(screen.getByRole('button', { name: 'Choose Seller' })).toBeInTheDocument()
  })

  it('shows a prepaid plan without a renew button, continued by choosing an auto-pay plan', async () => {
    setMockPlan(ids.kaveriClinic, 'seller')
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)

    const periodEnd = formatDate(kaveriPeriodEnd(), 'Asia/Kolkata')
    expect(await screen.findByText(new RegExp(`^Paid until ${periodEnd}. Nothing is charged automatically; choose a plan with auto-pay`))).toBeInTheDocument()
    expect(screen.queryByText(/Your plan ends in/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Renew' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Change plan' })).toBeInTheDocument()
  })

  it('shows the three plans in order with the saving from each plan’s own prices', async () => {
    signIn()
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans`)

    const cards = await screen.findAllByRole('listitem', { name: / plan$/ })
    expect(cards.map((card) => card.getAttribute('aria-label'))).toEqual(['Marketer plan', 'Seller plan', 'Complete plan'])
    expect(within(cards[0]).getByText('₹999')).toBeInTheDocument()
    expect(within(cards[1]).getByText('₹1,499')).toBeInTheDocument()
    expect(within(cards[2]).getByText('₹1,999')).toBeInTheDocument()
    expect(within(cards[2]).getByText('Recommended')).toBeInTheDocument()
    expect(within(cards[0]).getByText('Unlimited contacts')).toBeInTheDocument()
    expect(within(cards[2]).getByText('2 WhatsApp numbers')).toBeInTheDocument()
    expect(within(cards[2]).getByText('5 team members')).toBeInTheDocument()
    expect(within(cards[0]).getByText('Save 20% with annual billing')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Talk to sales' })).toHaveAttribute('href', 'mailto:sales@upchatz.com')

    // Each annual price is 20% off twelve months of its own monthly price.
    expect(await screen.findByRole('radio', { name: /Annual.*Save 20%/ })).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: /Annual/ }))
    expect(await screen.findByText('works out to ₹1,599.17 a month · Save 20%')).toBeInTheDocument()
    expect(screen.queryByText(/months free/)).not.toBeInTheDocument()
  })

  it.each([
    [['sell'], 'Seller'],
    [['marketing'], 'Marketer'],
    [['support', 'marketing'], 'Marketer'],
    [['sell', 'support'], 'Complete'],
    [[], 'Complete'],
  ] as const)('preselects a plan from the goals %j during the trial', async (goals, planName) => {
    setMockWorkspaceGoals(ids.sharmaSweets, [...goals])
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans`)

    const card = await screen.findByRole('listitem', { name: `${planName} plan` })
    expect(await within(card).findByText('Suggested for you')).toBeInTheDocument()
    expect(screen.getAllByText('Suggested for you')).toHaveLength(1)
    expect(within(card).getByRole('button', { name: `Choose ${planName}` })).toHaveClass('bg-ink')
  })

  it('shows a retired current plan with its limits and a note that it is no longer offered', async () => {
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing/plans`)

    expect(await screen.findByText("You're on the Starter plan, which is no longer offered")).toBeInTheDocument()
    expect(screen.getByText(/1 WhatsApp number · 2 team members · 5,000 contacts · Sell on WhatsApp/)).toBeInTheDocument()
    expect(screen.queryByRole('listitem', { name: 'Starter plan' })).not.toBeInTheDocument()
    expect(screen.queryByText('Suggested for you')).not.toBeInTheDocument()
  })

  it('names a retired plan on the billing page without offering to renew it', async () => {
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)

    expect(await screen.findByText(/The Starter plan is no longer offered/)).toBeInTheDocument()
    expect(screen.getByText('Starter')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Renew' })).not.toBeInTheDocument()
  })

  it('lists what each plan includes, as on the landing page, and hides API access', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans`)

    const seller = await screen.findByRole('listitem', { name: 'Seller plan' })
    for (const feature of plans.find((plan) => plan.id === 'seller')!.features) {
      expect(within(seller).getByText(feature)).toBeInTheDocument()
    }
    expect(within(seller).getByText('Catalog and shop bot with a cart in chat')).toBeInTheDocument()
    const marketer = screen.getByRole('listitem', { name: 'Marketer plan' })
    expect(within(marketer).getByText('Campaigns, sent now or scheduled')).toBeInTheDocument()
    const complete = screen.getByRole('listitem', { name: 'Complete plan' })
    expect(within(complete).getByText('Everything in Seller')).toBeInTheDocument()
    expect(screen.getAllByText('Analytics reports')).toHaveLength(3)
    expect(screen.queryByText('scheduled_campaigns')).not.toBeInTheDocument()
    // Every plan has the developer API (by its features), so the unused `api_access` key isn't shown.
    expect(screen.queryByText('API access')).not.toBeInTheDocument()
    expect(within(marketer).getByText('API to send utility and marketing templates from your website')).toBeInTheDocument()
  })

  it('shows an interval without a price as not available and blocks its checkout', async () => {
    const base = { limits: { whatsapp_numbers: 2, members: 5, contacts: 25000 }, features: [], first_month_offer: null }
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/plans/'), () =>
        Response.json([
          { id: 'seller', name: 'Seller', monthly_price_paise: 149900, annual_price_paise: 1439000, ...base },
          { id: 'complete', name: 'Complete', monthly_price_paise: 199900, annual_price_paise: null, ...base },
        ] satisfies Schemas['Plan'][]),
      ),
    )
    signIn()
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/billing/plans?interval=annual`)

    expect(await screen.findByText('Not available')).toBeInTheDocument()
    expect(screen.getByText("Annual billing can't be bought right now.")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose Complete' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Choose Seller' })).toBeEnabled()
    // The recommended plan has no annual price, so the toggle doesn't promise a saving.
    expect(screen.getByRole('radio', { name: 'Annual' })).toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: 'Monthly' }))
    expect(screen.queryByText('Not available')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose Complete' })).toBeEnabled()
  })

  it('warns in the last 7 days of a prepaid plan', async () => {
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/subscription/'), () =>
        Response.json({
          plan: { id: 'starter', name: 'Starter', monthly_price_paise: 99900, annual_price_paise: 999000, limits: { whatsapp_numbers: 1, members: 2, contacts: 5000 }, features: [], first_month_offer: null },
          status: 'active',
          interval: 'monthly',
          trial_ends_at: null,
          current_period_start: daysAgo(27),
          current_period_end: new Date(Date.now() + 2.5 * 86_400_000).toISOString(),
          cancel_at_period_end: false,
          provider: 'cashfree',
          payment_mode: 'one_time',
          auto_renews: false,
          gst_rate_percent: 0,
          checkout_provider: 'cashfree',
          can_send: true,
          send_block_reason: null,
          trial_offer: {
            can_buy_trial: false,
            trial_unavailable_reason: 'not_needed',
            trial: null,
            purchased: false,
            trial_ends_at: null,
            offer: null,
            offer_used: false,
          },
          next_charge: null,
          offer_month: null,
          scheduled_plan: null,
        } satisfies Schemas['Subscription']),
      ),
    )
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)

    expect(await screen.findByText('Your plan ends in 3 days')).toBeInTheDocument()
    expect(screen.getByText(/Choose a plan with auto-pay before/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Renew' })).not.toBeInTheDocument()
  })

  it('verifies a Cashfree order when the browser returns with cf_order_id', async () => {
    const bodies: unknown[] = []
    server.use(
      http.untyped.post(apiUrl('/api/v1/billing/subscription/verify/'), async ({ request }) => {
        bodies.push(await request.json())
        return errorResponse(409, 'payment_not_completed', "The payment wasn't completed. You haven't been charged.")
      }),
    )
    signIn(ids.farhan)
    const { router } = renderDashboard(`/app/w/${ids.kaveriClinic}/billing?cf_order_id=upc_0123456789abcdef0123456789abcdef`)

    expect(await screen.findByText('Payment not completed')).toBeInTheDocument()
    expect(bodies).toEqual([{ order_id: 'upc_0123456789abcdef0123456789abcdef' }])
    expect(new URLSearchParams(router.state.location.search).has('cf_order_id')).toBe(false)
  })

  it('requires the state to match the GSTIN', async () => {
    signIn()
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/billing/profile`)

    await fill(user, await screen.findByLabelText(/^Legal name/), 'Sharma Sweets Private Limited')
    await user.type(screen.getByLabelText(/^GSTIN/), '08AABCS1429B1ZX')
    await user.selectOptions(screen.getByLabelText(/^State/), '27')
    await user.type(screen.getByLabelText(/^Phone/), '9829012345')
    await fill(user, screen.getByLabelText(/^Address line 1/), 'Shop 12, Johari Bazar')
    await user.type(screen.getByLabelText(/^City/), 'Jaipur')
    await user.type(screen.getByLabelText(/^PIN code/), '302003')
    await user.click(screen.getByRole('button', { name: 'Save billing details' }))

    expect(await screen.findByText('Must match the first two digits of the GSTIN.')).toBeInTheDocument()
    expect(screen.getByLabelText(/^State/)).toHaveAttribute('aria-invalid', 'true')
  })

  it('shows invoices in rupees without GST columns and hides owner actions from admins', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)

    expect((await screen.findAllByText('UPC/2026-27/000142')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('₹9,990.00').length).toBeGreaterThan(0)
    expect(screen.queryByRole('columnheader', { name: 'GST' })).not.toBeInTheDocument()
    expect(screen.getByText('₹9,990 / year')).toBeInTheDocument()
    expect(screen.getByText('Only the workspace owner can change the plan or cancel.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel plan' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Renew' })).not.toBeInTheDocument()
  })

  it('downloads an invoice PDF through the authenticated client', async () => {
    const requested: string[] = []
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/invoices/:id/pdf/'), ({ request, params }) => {
        requested.push(`${params.id} ${request.headers.get('Authorization')?.split(' ')[0]}`)
        return new Response('%PDF-1.4', {
          headers: { 'Content-Type': 'application/pdf', 'Content-Disposition': 'attachment; filename="UPC-2026-27-000150.pdf"' },
        })
      }),
    )
    const createObjectURL = vi.fn(() => 'blob:invoice')
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() })
    const saved: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download)
    })

    signIn()
    const { user } = renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)
    const [button] = await screen.findAllByRole('button', { name: /^Download invoice .* as PDF$/ })
    await user.click(button)

    await waitFor(() => expect(saved).toEqual(['UPC-2026-27-000150.pdf']))
    expect(requested).toHaveLength(1)
    expect(requested[0]).toMatch(/ Bearer$/)
    expect(screen.queryByText('PDF not ready')).not.toBeInTheDocument()
    Reflect.deleteProperty(URL, 'createObjectURL')
    Reflect.deleteProperty(URL, 'revokeObjectURL')
  })

  it('shows the GST breakdown on invoices that charged GST', async () => {
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/invoices/'), () =>
        Response.json({
          next: null,
          previous: null,
          results: [
            {
              id: '7b3c0d64-5f1e-4c55-9a0b-2b7f1c9e0a11',
              number: 'UPC/2026-27/000150',
              status: 'paid',
              issued_at: daysAgo(10),
              period_start: daysAgo(10),
              period_end: daysAgo(-355),
              list_price_paise: null,
              discount_paise: 0,
              promo_code: '',
              subtotal_paise: 999000,
              cgst_paise: 89910,
              sgst_paise: 89910,
              igst_paise: 0,
              total_paise: 1178820,
              download_url: '/api/v1/billing/invoices/7b3c0d64-5f1e-4c55-9a0b-2b7f1c9e0a11/pdf/',
            },
          ] satisfies Schemas['Invoice'][],
        }),
      ),
    )
    signIn()
    renderDashboard(`/app/w/${ids.kaveriClinic}/billing`)

    expect((await screen.findAllByText('CGST ₹899.10')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('₹11,788.20').length).toBeGreaterThan(0)
  })
})
