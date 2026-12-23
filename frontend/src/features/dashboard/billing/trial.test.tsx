import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Schemas } from '../../../api/types'
import { formatDate } from '../../../lib/datetime'
import { ids } from '../../../mocks/seed'
import { fill, findDialog, renderDashboard, signIn } from '../../../test/render'
import { inboxMockIds } from '../inbox/mockData'
import { setMockAwaitingPayment, setMockCheckoutProvider, setMockTrialSettings } from './mocks'
import { upiNote } from './trial'

// Tests run in live API mode; Razorpay Checkout resolves at once (or fails, see `razorpayFailure`).
let razorpayFailure: Error | null = null
const razorpayOpened = vi.fn()
vi.mock('../../../lib/integrations/razorpay', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/razorpay')>()
  return {
    ...actual,
    openRazorpayCheckout: async (session: Schemas['CheckoutSession']) => {
      razorpayOpened(session)
      if (razorpayFailure) throw razorpayFailure
      const common = { razorpay_payment_id: 'pay_test_0001', razorpay_signature: 'test_signature' }
      return session.order_id
        ? { ...common, razorpay_order_id: session.order_id }
        : { ...common, razorpay_subscription_id: session.subscription_id ?? '' }
    },
  }
})

afterEach(() => {
  vi.useRealTimers()
  razorpayFailure = null
  razorpayOpened.mockReset()
  setMockCheckoutProvider('razorpay')
})

const DAY = 86_400_000
const ws = `/app/w/${ids.sharmaSweets}`
const slow = { timeout: 20_000 }
const day = (offsetDays: number) => formatDate(new Date(Date.now() + offsetDays * DAY).toISOString(), 'Asia/Kolkata')

type User = ReturnType<typeof renderDashboard>['user']

async function fillProfile(user: User) {
  await fill(user, await screen.findByLabelText(/^Legal name/, undefined, slow), 'Sharma Sweets Private Limited')
  await user.type(screen.getByLabelText(/^GSTIN/), '08aabcs1429b1zx')
  const email = screen.getByLabelText(/^Invoice email/)
  await user.clear(email)
  await fill(user, email, 'accounts@sharmasweets.in')
  await fill(user, screen.getByLabelText(/^Address line 1/), 'Shop 12, Johari Bazar')
  await user.type(screen.getByLabelText(/^City/), 'Jaipur')
  await user.type(screen.getByLabelText(/^PIN code/), '302003')
}

/** Saves the billing details up front, so checkouts open without the detour. */
async function saveProfile() {
  const { user, unmount } = renderDashboard(`${ws}/billing/profile`)
  await fillProfile(user)
  await user.click(screen.getByRole('button', { name: 'Save billing details' }))
  expect(await screen.findByText('Billing details saved')).toBeInTheDocument()
  unmount()
}

/** Buys the trial from the banner, through the billing details form; returns the success dialog. */
async function buyTrial(user: User) {
  const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
  await user.click(within(banner).getByRole('button', { name: 'Start trial' }))
  let dialog = await findDialog({ name: 'Start your 14-day trial' })
  await user.click(within(dialog).getByRole('button', { name: 'Pay ₹99.00' }))
  expect(await screen.findByRole('heading', { level: 1, name: 'Billing details' })).toBeInTheDocument()
  await fillProfile(user)
  await user.click(screen.getByRole('button', { name: 'Save and continue' }))
  dialog = await findDialog({ name: 'Start your 14-day trial' })
  await user.click(within(dialog).getByRole('button', { name: 'Pay ₹99.00' }))
  return findDialog({ name: 'Your trial has started' })
}

describe('awaiting payment gate', () => {
  it('shows the owner a banner with the trial price from the API on every page', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    const { router } = renderDashboard(`${ws}/contacts`)

    const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
    expect(within(banner).getByText('Start your 14-day trial for ₹99')).toBeInTheDocument()
    expect(within(banner).getByText(/nothing can be sent/)).toBeInTheDocument()
    expect(within(banner).getByRole('button', { name: 'Start trial' })).toBeInTheDocument()

    await router.navigate(`${ws}/home`)
    expect(await screen.findByRole('region', { name: 'Trial' })).toBeInTheDocument()
  })

  it('follows the trial settings and tells other members to ask the owner', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    setMockTrialSettings({ pricePaise: 14_900, days: 7 })
    signIn(ids.priya)
    renderDashboard(`${ws}/contacts`)

    const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
    expect(within(banner).getByText('Start your 7-day trial for ₹149')).toBeInTheDocument()
    expect(within(banner).getByText(/Ask the workspace owner to start the trial/)).toBeInTheDocument()
    expect(within(banner).queryByRole('button')).not.toBeInTheDocument()
  })

  it('offers a plan instead when the business already used its trial', async () => {
    setMockAwaitingPayment(ids.sharmaSweets, { trialUsed: true })
    signIn()
    renderDashboard(`${ws}/billing`)

    const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
    expect(within(banner).getByText('Choose a plan to start')).toBeInTheDocument()
    expect(within(banner).getByRole('link', { name: 'Choose a plan' })).toHaveAttribute('href', `${ws}/billing/plans`)
    expect(await screen.findByText(/This business has already used its trial/)).toBeInTheDocument()
  })

  it('disables the inbox composer with the reason, but keeps internal notes', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    const { user } = renderDashboard(`${ws}/inbox/${inboxMockIds.ananya}`)

    const composer = await screen.findByRole('textbox', { name: 'Reply' }, slow)
    await waitFor(() => expect(composer).toBeDisabled())
    expect(composer).toHaveAttribute('placeholder', 'Start your trial to send messages')
    expect(screen.getByText(/Replies and templates can't be sent until the trial or a plan is paid/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose a template' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Internal note' }))
    expect(screen.getByRole('textbox', { name: 'Internal note' })).toBeEnabled()
  })

  it.each([
    ['campaigns', 'Campaigns'],
    ['store', 'Store setup'],
    ['orders', 'Orders'],
  ])('replaces %s with a start-trial panel', async (path, title) => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    renderDashboard(`${ws}/${path}`)

    expect(await screen.findByRole('heading', { name: `Start your trial to use ${title}` }, slow)).toBeInTheDocument()
    expect(screen.queryByText(/included in your plan/)).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Start trial' }).length).toBeGreaterThan(0)
  })

  it('explains on automations that rules and flows send nothing yet', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    renderDashboard(`${ws}/automations/flows`)

    expect(await screen.findByText(/Rules and flows don't send replies until the trial or a plan is paid/, undefined, slow)).toBeInTheDocument()
    expect(screen.queryByText("Chatbot flows aren't included in your plan")).not.toBeInTheDocument()
  })

  it('keeps connecting WhatsApp available', async () => {
    setMockAwaitingPayment(ids.kaveriClinic)
    signIn(ids.farhan)
    renderDashboard(`/app/w/${ids.kaveriClinic}/whatsapp`)

    expect(await screen.findByRole('button', { name: 'Connect WhatsApp' }, slow)).toBeEnabled()
    expect(screen.getByRole('region', { name: 'Trial' })).toBeInTheDocument()
  })
})

describe('trial checkout', () => {
  it('states the terms before paying, then starts the trial and its first-month offer', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    const { user } = renderDashboard(`${ws}/billing`)

    const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
    await user.click(within(banner).getByRole('button', { name: 'Start trial' }))
    const dialog = await findDialog({ name: 'Start your 14-day trial' })
    const terms = within(dialog).getByLabelText('Trial terms')
    expect(within(terms).getByText(/₹99.00/)).toBeInTheDocument()
    expect(within(terms).getByText(`${day(14)}, if you start today`)).toBeInTheDocument()
    expect(within(terms).getByText('No automatic charge after the trial')).toBeInTheDocument()
    expect(within(dialog).getByText(/The Complete plan: 2 WhatsApp numbers, 5 team members, Unlimited contacts/)).toBeInTheDocument()
    expect(await within(dialog).findByText(new RegExp(`Choose any monthly plan by ${day(21)}`))).toBeInTheDocument()
    expect(within(dialog).getByText(/pay 50% less for your first month \(Complete: ₹999.50 instead of ₹1,999\)/)).toBeInTheDocument()
    expect(within(dialog).queryByText(/\bfree\b/i)).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Not now' }))

    const success = await buyTrial(user)
    expect(razorpayOpened).toHaveBeenCalledWith(
      expect.objectContaining({ provider: 'razorpay', payment_mode: 'one_time', order_id: expect.stringMatching(/^order_/), amount_paise: 9900 }),
    )
    expect(within(success).getByText(new RegExp(`Your Complete trial runs until ${day(14)}`))).toBeInTheDocument()
    expect(within(success).getByText('Nothing is charged automatically when the trial ends.')).toBeInTheDocument()
    expect(within(success).getByText(`Choose a monthly plan by ${day(21)} to pay 50% less for your first month.`)).toBeInTheDocument()
    await user.click(within(success).getByRole('button', { name: 'Done' }))

    await waitFor(() => expect(screen.queryByRole('region', { name: 'Trial' })).not.toBeInTheDocument())
    expect(await screen.findByText('Paid trial of the Complete plan')).toBeInTheDocument()
    expect(screen.getByText(/Nothing is charged automatically when it ends/)).toBeInTheDocument()
    expect(screen.getByText('Your first month is 50% off')).toBeInTheDocument()
  }, 40_000)
})

describe('plans with the first-month offer', () => {
  it('shows offer prices and terms, pays the first month, and cancels in the offer month', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    const { user, router } = renderDashboard(`${ws}/billing`)
    const success = await buyTrial(user)
    await user.click(within(success).getByRole('button', { name: 'Done' }))

    await router.navigate(`${ws}/billing/plans`)
    const complete = await screen.findByRole('listitem', { name: 'Complete plan' })
    expect(await within(complete).findByText('₹999.50')).toBeInTheDocument()
    expect(within(complete).getByText('Normally', { exact: false }).closest('s')).toHaveTextContent('₹1,999')
    expect(within(complete).getByText('for your first month')).toBeInTheDocument()
    expect(within(complete).getByText(`then ₹1,999 a month from ${day(44)} by auto-pay`)).toBeInTheDocument()
    expect(within(complete).getByText('50% off your first month')).toBeInTheDocument()

    // Annual has no offer.
    await user.click(screen.getByRole('radio', { name: /Annual/ }))
    expect(within(screen.getByRole('listitem', { name: 'Complete plan' })).queryByText('for your first month')).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Monthly' }))

    await user.click(within(screen.getByRole('listitem', { name: 'Complete plan' })).getByRole('button', { name: 'Choose Complete' }))
    const dialog = await findDialog({ name: 'Confirm your Complete plan' })
    expect(within(dialog).getByText('₹999.50 for your first month (50% off)')).toBeInTheDocument()
    expect(within(dialog).getByText(`₹1,999.00 on ${day(44)}`)).toBeInTheDocument()
    expect(within(dialog).getByText('₹1,999.00 every month by auto-pay')).toBeInTheDocument()
    expect(
      within(dialog).getByText("Cancel any time in Billing; you keep access until the end of the paid month and won't be charged again."),
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/UPI AutoPay or a card/)).toBeInTheDocument()
    expect(razorpayOpened).toHaveBeenCalledTimes(1) // only the trial so far
    await user.click(within(dialog).getByRole('button', { name: 'Pay ₹999.50 and approve auto-pay' }))

    expect(await screen.findByText("You're on the Complete plan")).toBeInTheDocument()
    expect(razorpayOpened).toHaveBeenLastCalledWith(
      expect.objectContaining({ payment_mode: 'autopay', subscription_id: expect.stringMatching(/^sub_/), order_id: null }),
    )
    expect(await screen.findByText('First month paid at 50% off: ₹999.50.')).toBeInTheDocument()
    expect(screen.getByText(`Renews automatically on ${day(44)}. Next charge: ₹1,999.00 by auto-pay.`)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Cancel subscription' }))
    const cancel = await findDialog({ name: 'Cancel subscription?' })
    expect(within(cancel).getByText(/You paid ₹999.50 for your first month at 50% off/)).toBeInTheDocument()
    expect(within(cancel).getByRole('radio', { name: /At the end of your first month/ })).toBeChecked()
    expect(within(cancel).queryByRole('radio', { name: /Immediately/ })).not.toBeInTheDocument()
    await user.click(within(cancel).getByRole('button', { name: 'Cancel subscription' }))
    expect(
      await screen.findByText(`Your subscription ends on ${day(44)}. You keep access until then and won't be charged again.`),
    ).toBeInTheDocument()
  }, 60_000)

  it("shows Razorpay's message when a payment method is unavailable and keeps the terms open", async () => {
    signIn()
    await saveProfile()
    razorpayFailure = new Error('UPI AutoPay is not enabled for this merchant.')
    const { user } = renderDashboard(`${ws}/billing/plans`)
    await user.click(await screen.findByRole('button', { name: 'Choose Complete' }, slow))
    let dialog = await findDialog({ name: 'Confirm your Complete plan' })
    // Without an offer the first charge is the plan price.
    expect(within(dialog).getByText('₹1,999.00 for your first month')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Pay ₹1,999.00 and approve auto-pay' }))

    dialog = await findDialog({ name: 'Confirm your Complete plan' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('UPI AutoPay is not enabled for this merchant.')
    razorpayFailure = null
    await user.click(within(dialog).getByRole('button', { name: 'Pay ₹1,999.00 and approve auto-pay' }))
    expect(await screen.findByText('Payment received')).toBeInTheDocument()
  }, 40_000)

  it('has no pay-once choice or promo code field', async () => {
    signIn()
    renderDashboard(`${ws}/billing/plans`)

    expect(await screen.findByRole('radio', { name: 'Monthly' }, slow)).toBeInTheDocument()
    await screen.findAllByRole('listitem', { name: / plan$/ })
    expect(screen.queryByRole('radio', { name: 'Pay once' })).not.toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Auto-pay' })).not.toBeInTheDocument()
    expect(screen.queryByText(/promo code/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/promo/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/\bfree\b/i)).not.toBeInTheDocument()
  })
})

describe('changing an auto-pay plan', () => {
  it('asks to cancel first, then starts the new plan when the old one ends, with no discount', async () => {
    signIn()
    await saveProfile()
    vi.useFakeTimers({ toFake: ['Date'] })
    const { user, router } = renderDashboard(`${ws}/billing/plans`)
    await user.click(await screen.findByRole('button', { name: 'Choose Seller' }, slow))
    const first = await findDialog({ name: 'Confirm your Seller plan' })
    await user.click(within(first).getByRole('button', { name: /^Pay .* and approve auto-pay$/ }))
    expect(await screen.findByText('Payment received')).toBeInTheDocument()
    // Past the mock webhook delay, the plan is active.
    vi.setSystemTime(Date.now() + 10_000)
    const now = new Date()
    const periodEnd = formatDate(new Date(new Date(now).setMonth(now.getMonth() + 1)).toISOString(), 'Asia/Kolkata')
    await router.navigate(`${ws}/billing/plans`)

    expect(
      await screen.findByText(
        `To change your plan, first cancel your current plan in Billing. You keep it until ${periodEnd}, then your new plan starts with no gap.`,
        undefined,
        slow,
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to Billing' })).toHaveAttribute('href', `${ws}/billing`)
    expect(screen.getByRole('button', { name: 'Choose Complete' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Current plan' })).toBeDisabled()

    await user.click(screen.getByRole('link', { name: 'Go to Billing' }))
    await user.click(await screen.findByRole('button', { name: 'Cancel subscription' }))
    const cancel = await findDialog({ name: 'Cancel subscription?' })
    expect(within(cancel).getByText(`To switch plans, cancel here and then choose the new plan: it starts on ${periodEnd}.`)).toBeInTheDocument()
    await user.click(within(cancel).getByRole('button', { name: 'Cancel subscription' }))
    expect(await screen.findByText(/Your subscription ends on/)).toBeInTheDocument()

    await router.navigate(`${ws}/billing/plans`)
    expect(await screen.findByText(`Your current plan runs until ${periodEnd}`)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Choose Complete' }))
    const dialog = await findDialog({ name: 'Confirm your Complete plan' })
    expect(within(dialog).getByText(`Your new plan starts on ${periodEnd}.`)).toBeInTheDocument()
    expect(within(dialog).getByText('Nothing today')).toBeInTheDocument()
    expect(within(dialog).getByText(`₹1,999.00 on ${periodEnd}`)).toBeInTheDocument()
    expect(within(dialog).getByText('Razorpay may place a small refundable check to approve the mandate.')).toBeInTheDocument()
    expect(within(dialog).queryByText(/% off/)).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Approve auto-pay' }))

    expect(await screen.findByText('Auto-pay is set up')).toBeInTheDocument()
    expect(await screen.findByText(`Your next plan starts on ${periodEnd}: ₹1,999.00 by auto-pay.`)).toBeInTheDocument()
  }, 60_000)
})

describe('upiNote', () => {
  it('says UPI AutoPay is out above ₹15,000 and promises nothing below it', () => {
    expect(upiNote(1_919_000)).toMatch(/above ₹15,000, so UPI AutoPay can't be used/)
    expect(upiNote(1_500_000)).not.toMatch(/can't be used/)
    expect(upiNote(199_900)).not.toMatch(/automatically|silent/i)
  })
})
