import type { Schemas } from '../../../api/types'
import { site } from '../../../config/site'
import { db } from '../../../mocks/db'
import { MOCK_TRIAL_PLAN_ID, mockMetaRates, mockPlanById, mockPlans } from '../../../mocks/plans'
import { daysAgo, ids, seedWorkspaces } from '../../../mocks/seed'
import { authorize, errorResponse, http, mockDelay, notFound, nowIso, paginate, uuid, validationError } from '../../../mocks/utils'
import type { AreaMockHandlers } from '../registry/types'
import { phoneNumbersFor } from '../whatsapp/mockState'
import { GST_STATES, GSTIN_PATTERN, normalizePhone, PHONE_PATTERN } from './gst'
import { offerDiscount } from './trial'

/**
 * Billing handlers (docs/contracts/billing-paid-trial.md on top of billing-razorpay.md).
 *
 * - New workspaces (created at runtime) start `awaiting_payment`: nothing can be sent until the trial
 *   or a plan is paid. The seeded demo workspaces keep their seeded states (Sharma Sweets on a trial,
 *   Kaveri on a prepaid retired plan).
 * - `trial/checkout/` returns a Razorpay order for the trial price; verify (`razorpay_order_id`) starts
 *   the paid trial and its first-month offer at once.
 * - Plan checkouts are Razorpay auto-pay only, with `terms`. Monthly with the offer: verify confirms at
 *   once (the mandate was approved and the first month paid). Without it: verify marks the
 *   subscription `pending` and it turns `active` a few seconds later (like the webhook). An active
 *   auto-pay plan must be cancelled first (409 `subscription_active`); after cancelling (or on a
 *   prepaid plan) the new plan starts when the paid period ends, nothing charged today.
 * - Cashfree (`setMockCheckoutProvider('cashfree')`) keeps its one-time orders, as the backend does.
 * - Promo codes are switched off: 400 `promo_codes_unavailable`.
 */

type Plan = Schemas['Plan']
type Subscription = Schemas['Subscription']
type Profile = Schemas['BillingProfile']
type Invoice = Schemas['Invoice']
type Interval = Schemas['BillingIntervalEnum']
type Provider = Schemas['PaymentProviderEnum']
type CheckoutTerms = Schemas['CheckoutTerms']
type FirstMonthOffer = Schemas['FirstMonthOffer']

/** What the mock stores; the API adds the derived fields (`present`). */
type StoredSubscription = Omit<Subscription, 'auto_renews' | 'gst_rate_percent' | 'checkout_provider' | 'can_send' | 'send_block_reason' | 'trial_offer' | 'next_charge' | 'offer_month' | 'scheduled_plan'>

/** Mock supplier state (Karnataka): same-state customers get CGST + SGST, others IGST. */
const SUPPLIER_STATE = '29'
const ACTIVATION_DELAY_MS = 6000
const DAY_MS = 86_400_000
/** Seeded workspaces without their own billing row are on the old trial, counted from creation. */
const SEEDED_TRIAL_DAYS = 14
const SEEDED_IDS = new Set<string>(seedWorkspaces.map((workspace) => workspace.id))

/** The admin's trial settings (`TrialSettings`), with the contract's defaults. */
export type MockTrialSettings = { pricePaise: number; days: number; discountPercent: number; offerDaysAfterTrial: number; onSale: boolean }
const DEFAULT_TRIAL_SETTINGS: MockTrialSettings = { pricePaise: 9900, days: 14, discountPercent: 50, offerDaysAfterTrial: 7, onSale: true }

let checkoutProvider: Provider = 'razorpay'
let trialSettings: MockTrialSettings = { ...DEFAULT_TRIAL_SETTINGS }

/** Test hook: which gateway new checkouts use (the backend's `BILLING_PROVIDER`). */
export function setMockCheckoutProvider(provider: Provider) {
  checkoutProvider = provider
}

/** Test hook: change the trial settings (reset with the mock database). */
export function setMockTrialSettings(changes: Partial<MockTrialSettings>) {
  syncWithDb()
  trialSettings = { ...trialSettings, ...changes }
}

/** Plans a checkout may buy: only the active ones (legacy plans left checkout). */
const activePlanById = (id: string) => mockPlans.find((plan) => plan.id === id)

/** A one-time payment: the trial (a Razorpay order) or a Cashfree plan order (`upc_…`). */
type MockOrder = { kind: 'trial' | 'plan'; provider: Provider; orderId: string; plan: Plan; interval: Interval; paid: boolean; amountPaise: number }

/** A Razorpay auto-pay checkout (`AutopayCheckout`): what the owner saw before approving. */
type AutopayCheckout = {
  subscriptionId: string
  plan: Plan
  interval: Interval
  listPaise: number
  discountPercent: number | null
  firstChargePaise: number
  recurringPaise: number
  /** When the first full charge happens. */
  nextChargeAt: string
  /** Set when the plan starts after the current paid period (nothing charged today). */
  startsAt: string | null
}

/** The paid trial (`TrialPurchase`), snapshotted at purchase. */
type TrialPurchase = { startedAt: string; endsAt: string; offerEndsAt: string; discountPercent: number; offerUsedAt: string | null }

type BillingRecord = {
  subscription: StoredSubscription
  profile: Profile
  invoices: Invoice[]
  checkout: AutopayCheckout | null
  /** An approved auto-pay plan that starts when the current paid period ends. */
  scheduled: AutopayCheckout | null
  orders: Map<string, MockOrder>
  activateAt: number | null
  trial: TrialPurchase | null
  /** The business (owner, email or number) already bought a trial in another workspace. */
  trialUsedElsewhere: boolean
  /** The auto-pay plan's recurring charge (GST-inclusive), once one is running. */
  recurringPaise: number | null
  /** End of the discounted first month while it runs (no full charge yet). */
  offerPeriodEnd: string | null
  /** Discount and amount of the confirmed discounted first month. */
  offerPaid: { percent: number; paidPaise: number } | null
}

const emptyProfile: Profile = {
  legal_name: '',
  gstin: '',
  email: '',
  phone: '',
  address_line1: '',
  address_line2: '',
  city: '',
  state_code: '',
  postal_code: '',
}

function trialing(endsAt: string): StoredSubscription {
  return {
    plan: mockPlanById(MOCK_TRIAL_PLAN_ID)!,
    status: 'trialing',
    interval: 'monthly',
    trial_ends_at: endsAt,
    current_period_start: null,
    current_period_end: null,
    cancel_at_period_end: false,
    provider: null,
    payment_mode: null,
  }
}

function awaitingPayment(): StoredSubscription {
  return { ...trialing(''), status: 'awaiting_payment', trial_ends_at: null }
}

function newRecord(subscription: StoredSubscription): BillingRecord {
  return {
    subscription,
    profile: { ...emptyProfile },
    invoices: [],
    checkout: null,
    scheduled: null,
    orders: new Map(),
    activateAt: null,
    trial: null,
    trialUsedElsewhere: false,
    recurringPaise: null,
    offerPeriodEnd: null,
    offerPaid: null,
  }
}

/** Razorpay subscriptions bill by calendar month or year. */
function addPeriod(start: Date, interval: Interval): Date {
  const end = new Date(start)
  if (interval === 'annual') end.setFullYear(end.getFullYear() + 1)
  else end.setMonth(end.getMonth() + 1)
  return end
}

/** Prepaid periods, and the offer month, are 30 or 365 days. */
function addPrepaidPeriod(start: Date, interval: Interval): Date {
  return new Date(start.getTime() + (interval === 'annual' ? 365 : 30) * DAY_MS)
}

function taxes(subtotal: number, stateCode: string) {
  if (stateCode === SUPPLIER_STATE) {
    const half = Math.round((subtotal * site.gstRate) / 200)
    return { cgst_paise: half, sgst_paise: half, igst_paise: 0, total_paise: subtotal + half * 2 }
  }
  const igst = Math.round((subtotal * site.gstRate) / 100)
  return { cgst_paise: 0, sgst_paise: 0, igst_paise: igst, total_paise: subtotal + igst }
}

/** Price before GST, or null when the interval can't be bought (checkout refuses it with 409 `plan_unavailable`). */
const priceFor = (plan: Plan, interval: Interval) => (interval === 'annual' ? plan.annual_price_paise : plan.monthly_price_paise)
/** Invoice subtotal for a plan that was checked out, so it has a price. */
const subtotalFor = (plan: Plan, interval: Interval) => priceFor(plan, interval) ?? 0

let invoiceSequence = 142

type InvoiceDiscount = { listPaise: number; discountPaise: number }

function makeInvoice(
  number: number,
  price: number,
  stateCode: string,
  issuedAt: string,
  periodStart: string,
  periodEnd: string,
  discount: InvoiceDiscount | null = null,
): Invoice {
  const id = uuid()
  const subtotal = price - (discount?.discountPaise ?? 0)
  return {
    id,
    number: `UPC/2026-27/${String(number).padStart(6, '0')}`,
    status: 'paid',
    issued_at: issuedAt,
    period_start: periodStart,
    period_end: periodEnd,
    list_price_paise: discount?.listPaise ?? null,
    discount_paise: discount?.discountPaise ?? 0,
    promo_code: '',
    subtotal_paise: subtotal,
    ...taxes(subtotal, stateCode),
    download_url: `/api/v1/billing/invoices/${id}/pdf/`,
  }
}

function addInvoice(record: BillingRecord, price: number, periodStart: Date, periodEnd: Date, discount: InvoiceDiscount | null = null) {
  invoiceSequence += 1
  record.invoices.unshift(
    makeInvoice(invoiceSequence, price, record.profile.state_code, nowIso(), periodStart.toISOString(), periodEnd.toISOString(), discount),
  )
}

function build(): Map<string, BillingRecord> {
  invoiceSequence = 142
  const records = new Map<string, BillingRecord>()
  records.set(ids.sharmaSweets, newRecord(trialing(new Date(Date.now() + 9 * DAY_MS).toISOString())))
  // Kaveri is still on the retired Starter plan, paid once for a year.
  const starter = mockPlanById('starter')!
  records.set(ids.kaveriClinic, {
    ...newRecord({
      plan: starter,
      status: 'active',
      interval: 'annual',
      trial_ends_at: null,
      current_period_start: daysAgo(40),
      current_period_end: daysAgo(-325),
      cancel_at_period_end: false,
      provider: 'cashfree',
      payment_mode: 'one_time',
    }),
    profile: {
      legal_name: 'Kaveri Dental Clinic LLP',
      gstin: '29AAKFK4821M1Z3',
      email: 'accounts@kaveridental.in',
      phone: '+919845012345',
      address_line1: '14, 2nd Cross, 80 Feet Road',
      address_line2: 'Indiranagar',
      city: 'Bengaluru',
      state_code: '29',
      postal_code: '560038',
    },
    invoices: [
      makeInvoice(142, subtotalFor(starter, 'annual'), '29', daysAgo(40), daysAgo(40), daysAgo(-325)),
      makeInvoice(87, subtotalFor(starter, 'monthly'), '29', daysAgo(71), daysAgo(71), daysAgo(41)),
    ],
  })
  return records
}

let snapshot: unknown = null
let records = build()

/** Starts over whenever the mock database was reset. */
function syncWithDb() {
  if (snapshot === db.users) return
  snapshot = db.users
  records = build()
  trialSettings = { ...DEFAULT_TRIAL_SETTINGS }
}

function recordFor(workspaceId: string): BillingRecord {
  syncWithDb()
  let record = records.get(workspaceId)
  if (!record) {
    if (SEEDED_IDS.has(workspaceId)) {
      const workspace = db.workspaces.find((candidate) => candidate.id === workspaceId)
      const created = workspace ? new Date(workspace.created_at).getTime() : Date.now()
      record = newRecord(trialing(new Date(created + SEEDED_TRIAL_DAYS * DAY_MS).toISOString()))
    } else {
      // A new sign-up: nothing is paid yet.
      record = newRecord(awaitingPayment())
    }
    records.set(workspaceId, record)
  }
  return record
}

/** Test and demo hook: put a workspace on another plan (active or legacy) without a checkout. */
export function setMockPlan(workspaceId: string, planId: string) {
  const plan = mockPlanById(planId)
  if (!plan) throw new Error(`Unknown mock plan ${planId}`)
  const record = recordFor(workspaceId)
  record.subscription = { ...record.subscription, plan }
}

/** Test hook: a workspace that hasn't paid yet, like a new sign-up; `trialUsed` when the business already had a trial. */
export function setMockAwaitingPayment(workspaceId: string, { trialUsed = false }: { trialUsed?: boolean } = {}) {
  const record = recordFor(workspaceId)
  Object.assign(record, newRecord(awaitingPayment()), { profile: record.profile, trialUsedElsewhere: trialUsed })
}

/**
 * Test hook: change the workspace's subscription status in place, e.g. `expired` (the plan has
 * ended: nothing can be sent) and back to `active` (a new plan).
 */
export function setMockSubscriptionStatus(workspaceId: string, status: Subscription['status']) {
  const record = recordFor(workspaceId)
  record.subscription = { ...record.subscription, status, cancel_at_period_end: false }
}

const ENTITLED_STATUSES: readonly Subscription['status'][] = ['trialing', 'active', 'pending']

/**
 * Whether the workspace's plan includes a feature, like the backend's `entitlements.has_feature`.
 * Other areas' mocks gate on this (409 `feature_not_available`), see `mocks/handlers/entitlements.ts`.
 */
export function mockHasFeature(workspaceId: string, feature: string): boolean {
  const { subscription } = recordFor(workspaceId)
  return ENTITLED_STATUSES.includes(subscription.status) && subscription.plan.features.includes(feature)
}

/**
 * Like `entitlements.send_block_reason`: `trial_required` while awaiting payment, `plan_ended` once
 * access has ended (halted, cancelled, expired), null when sending is allowed.
 */
function blockReasonFor(status: Subscription['status']): Subscription['send_block_reason'] {
  if (status === 'awaiting_payment') return 'trial_required'
  return ENTITLED_STATUSES.includes(status) ? null : 'plan_ended'
}

export function mockSendBlockReason(workspaceId: string): Subscription['send_block_reason'] {
  return blockReasonFor(recordFor(workspaceId).subscription.status)
}

/** Like `entitlements.can_send` (409 `trial_required` / `plan_ended` on sends). */
export function mockCanSend(workspaceId: string): boolean {
  return mockSendBlockReason(workspaceId) === null
}

/** The offer window, while the paid trial's first-month offer can still be used. */
function openOffer(record: BillingRecord): { percent: number; endsAt: string; firstPeriodEnd: string } | null {
  const trial = record.trial
  if (!trial || trial.offerUsedAt || Date.now() >= Date.parse(trial.offerEndsAt)) return null
  const start = Math.max(Date.now(), Date.parse(trial.endsAt))
  return { percent: trial.discountPercent, endsAt: trial.offerEndsAt, firstPeriodEnd: addPrepaidPeriod(new Date(start), 'monthly').toISOString() }
}

/** The contract's offer amounts for a plan (monthly only), or null without an offer. */
function firstMonthOffer(record: BillingRecord, plan: Plan): FirstMonthOffer | null {
  const offer = openOffer(record)
  const list = plan.monthly_price_paise
  if (!offer || list === null) return null
  const subtotal = list - offerDiscount(list, offer.percent)
  const firstCharge = taxes(subtotal, record.profile.state_code).total_paise
  if (firstCharge < 100) return null
  return {
    discount_percent: offer.percent,
    list_price_paise: list,
    subtotal_paise: subtotal,
    first_charge_paise: firstCharge,
    first_period_end: offer.firstPeriodEnd,
    recurring_charge_paise: taxes(list, record.profile.state_code).total_paise,
  }
}

function trialPrice(record: BillingRecord) {
  return {
    price_paise: trialSettings.pricePaise,
    amount_paise: taxes(trialSettings.pricePaise, record.profile.state_code).total_paise,
    days: trialSettings.days,
  }
}

function trialOffer(record: BillingRecord): Schemas['TrialOffer'] {
  const awaiting = record.subscription.status === 'awaiting_payment'
  const used = Boolean(record.trial) || record.trialUsedElsewhere
  const canBuy = awaiting && trialSettings.onSale && !used
  const offer = openOffer(record)
  return {
    can_buy_trial: canBuy,
    trial_unavailable_reason: canBuy ? null : used ? 'already_used' : !awaiting ? 'not_needed' : 'not_on_sale',
    trial: canBuy ? trialPrice(record) : null,
    purchased: Boolean(record.trial),
    trial_ends_at: record.trial?.endsAt ?? null,
    offer: offer ? { discount_percent: offer.percent, ends_at: offer.endsAt, first_period_end_if_bought_now: offer.firstPeriodEnd } : null,
    offer_used: Boolean(record.trial?.offerUsedAt),
  }
}

function offerMonth(record: BillingRecord): Subscription['offer_month'] {
  const { subscription } = record
  const current = subscription.status === 'active' && subscription.payment_mode === 'autopay'
  if (!current || !record.offerPaid || record.offerPeriodEnd !== subscription.current_period_end) return null
  return { discount_percent: record.offerPaid.percent, paid_paise: record.offerPaid.paidPaise }
}

function nextCharge(record: BillingRecord): Subscription['next_charge'] {
  if (record.scheduled?.startsAt) return { at: record.scheduled.startsAt, amount_paise: record.scheduled.recurringPaise }
  const { subscription } = record
  if (subscription.status !== 'active' || subscription.payment_mode !== 'autopay' || subscription.cancel_at_period_end) return null
  if (!subscription.current_period_end) return null
  const amount = record.recurringPaise ?? taxes(subtotalFor(subscription.plan, subscription.interval), record.profile.state_code).total_paise
  return { at: subscription.current_period_end, amount_paise: amount }
}

/** The subscription as the API returns it: derived fields follow the current state. */
function present(record: BillingRecord): Subscription {
  const { subscription } = record
  return {
    ...subscription,
    auto_renews: subscription.payment_mode === 'autopay' && subscription.status === 'active' && !subscription.cancel_at_period_end,
    gst_rate_percent: site.gstRate,
    checkout_provider: checkoutProvider,
    can_send: blockReasonFor(subscription.status) === null,
    send_block_reason: blockReasonFor(subscription.status),
    trial_offer: trialOffer(record),
    next_charge: nextCharge(record),
    offer_month: offerMonth(record),
    scheduled_plan: record.scheduled?.startsAt
      ? { plan_id: record.scheduled.plan.id, interval: record.scheduled.interval, starts_at: record.scheduled.startsAt }
      : null,
  }
}

function startAutopay(record: BillingRecord, checkout: AutopayCheckout, start: Date) {
  const end = addPeriod(start, checkout.interval)
  record.subscription = {
    ...record.subscription,
    plan: checkout.plan,
    status: 'active',
    interval: checkout.interval,
    current_period_start: start.toISOString(),
    current_period_end: end.toISOString(),
    cancel_at_period_end: false,
    provider: 'razorpay',
    payment_mode: 'autopay',
  }
  record.recurringPaise = checkout.recurringPaise
  addInvoice(record, checkout.listPaise, start, end)
}

/** Simulates the Razorpay webhooks: a confirmed full-price checkout, and a scheduled plan starting. */
function settle(record: BillingRecord) {
  if (record.scheduled?.startsAt && Date.now() >= Date.parse(record.scheduled.startsAt)) {
    startAutopay(record, record.scheduled, new Date(record.scheduled.startsAt))
    record.scheduled = null
  }
  if (record.subscription.status !== 'pending' || record.activateAt === null || Date.now() < record.activateAt || !record.checkout) return
  startAutopay(record, record.checkout, new Date())
  record.subscription = { ...record.subscription, trial_ends_at: null }
  record.checkout = null
  record.activateAt = null
}

/** The approved offer checkout: the discounted first month runs until its first full charge. */
function confirmOffer(record: BillingRecord, checkout: AutopayCheckout) {
  const now = new Date()
  const end = new Date(checkout.nextChargeAt)
  record.subscription = {
    ...record.subscription,
    plan: checkout.plan,
    status: 'active',
    interval: 'monthly',
    current_period_start: now.toISOString(),
    current_period_end: end.toISOString(),
    cancel_at_period_end: false,
    provider: 'razorpay',
    payment_mode: 'autopay',
  }
  record.recurringPaise = checkout.recurringPaise
  const discountPaise = offerDiscount(checkout.listPaise, checkout.discountPercent ?? 0)
  addInvoice(record, checkout.listPaise, now, end, { listPaise: checkout.listPaise, discountPaise })
  if (record.trial) record.trial.offerUsedAt = now.toISOString()
  record.offerPeriodEnd = end.toISOString()
  record.offerPaid = { percent: checkout.discountPercent ?? 0, paidPaise: checkout.firstChargePaise }
  record.checkout = null
}

/** Fulfils a paid Cashfree order: same plan while active extends from the current end, anything else starts now. */
function fulfilPlanOrder(record: BillingRecord, order: MockOrder) {
  const now = new Date()
  const current = record.subscription
  const extend =
    current.status === 'active' &&
    current.payment_mode === 'one_time' &&
    current.plan.id === order.plan.id &&
    current.interval === order.interval &&
    current.current_period_end !== null &&
    new Date(current.current_period_end).getTime() > now.getTime()
  const periodStart = extend ? new Date(current.current_period_end!) : now
  const periodEnd = addPrepaidPeriod(periodStart, order.interval)
  record.subscription = {
    ...current,
    plan: order.plan,
    interval: order.interval,
    status: 'active',
    current_period_start: extend ? current.current_period_start : now.toISOString(),
    current_period_end: periodEnd.toISOString(),
    cancel_at_period_end: false,
    provider: order.provider,
    payment_mode: 'one_time',
  }
  addInvoice(record, subtotalFor(order.plan, order.interval), periodStart, periodEnd)
  order.paid = true
}

/** Starts the paid trial. A second payment (another tab) is refunded and changes nothing. */
function fulfilTrial(record: BillingRecord, order: MockOrder) {
  order.paid = true
  if (record.trial) return
  const now = new Date()
  const endsAt = new Date(now.getTime() + trialSettings.days * DAY_MS)
  record.trial = {
    startedAt: now.toISOString(),
    endsAt: endsAt.toISOString(),
    offerEndsAt: new Date(endsAt.getTime() + trialSettings.offerDaysAfterTrial * DAY_MS).toISOString(),
    discountPercent: trialSettings.discountPercent,
    offerUsedAt: null,
  }
  record.subscription = { ...trialing(endsAt.toISOString()), plan: order.plan }
  addInvoice(record, trialSettings.pricePaise, now, endsAt)
}

/** Stores phone numbers as E.164; Indian 10-digit numbers get +91. */
function toE164(value: string): string {
  const phone = normalizePhone(value)
  return /^\d{10}$/.test(phone) ? `+91${phone}` : phone
}

function profileErrors(profile: Profile): Record<string, string[]> {
  const errors: Record<string, string[]> = {}
  const required = ['legal_name', 'email', 'address_line1', 'city', 'state_code', 'postal_code'] as const
  for (const key of required) if (!profile[key].trim()) errors[key] = ['This field may not be blank.']
  if (profile.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(profile.email)) errors.email = ['Enter a valid email address.']
  if (profile.phone && !PHONE_PATTERN.test(profile.phone)) errors.phone = ['Enter a 10-digit Indian mobile number or an E.164 number.']
  if (profile.state_code && !GST_STATES.some((state) => state.code === profile.state_code)) {
    errors.state_code = [`"${profile.state_code}" is not a valid choice.`]
  }
  if (profile.postal_code && !/^\d{6}$/.test(profile.postal_code)) errors.postal_code = ['Enter a valid 6-digit PIN code.']
  if (profile.gstin && !GSTIN_PATTERN.test(profile.gstin)) {
    errors.gstin = ['Enter a valid GSTIN.']
  } else if (profile.gstin && profile.state_code && profile.gstin.slice(0, 2) !== profile.state_code) {
    errors.state_code = ['Must match the first two digits of the GSTIN.']
  }
  return errors
}

function isComplete(profile: Profile) {
  return Object.keys(profileErrors(profile)).length === 0
}

const verificationFailed = () =>
  errorResponse(400, 'payment_verification_failed', `We couldn't verify this payment. If money was deducted, contact ${site.email.support}.`)

const promoCodesUnavailable = () => errorResponse(400, 'promo_codes_unavailable', "Promo codes aren't available.")

const orderId = () => `order_mock${uuid().replace(/-/g, '').slice(0, 14)}`

function cancelHint(interval: Interval) {
  return `Cancel any time in Billing; you keep access until the end of the paid ${interval === 'annual' ? 'year' : 'month'} and won't be charged again.`
}

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/billing/plans/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    return response(200).json(mockPlans.map((plan) => ({ ...plan, first_month_offer: firstMonthOffer(record, plan) })))
  }),

  // Public: no auth and no workspace header (the landing pricing section reads it).
  http.get('/api/v1/billing/public-plans/', ({ response }) => {
    syncWithDb()
    const trial = trialSettings.onSale
      ? {
          price_paise: trialSettings.pricePaise,
          amount_paise: taxes(trialSettings.pricePaise, SUPPLIER_STATE).total_paise,
          days: trialSettings.days,
          first_month_discount_percent: trialSettings.discountPercent,
          offer_days_after_trial: trialSettings.offerDaysAfterTrial,
        }
      : null
    return response(200).json({ gst_rate_percent: site.gstRate, plans: mockPlans, meta_rates: mockMetaRates, trial })
  }),

  http.get('/api/v1/billing/subscription/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    settle(record)
    return response(200).json(present(record))
  }),

  // Promo codes are hidden from customers and refused (billing-paid-trial.md, rule 7).
  http.post('/api/v1/billing/promo-codes/check/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    return response.untyped(promoCodesUnavailable())
  }),

  http.post('/api/v1/billing/trial/checkout/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    if (!isComplete(record.profile)) {
      return response.untyped(errorResponse(409, 'billing_profile_required', 'Add your billing details before starting the trial.'))
    }
    if (record.trial || record.trialUsedElsewhere) {
      return response.untyped(errorResponse(409, 'trial_already_used', 'This business has already used its trial.'))
    }
    if (record.subscription.status !== 'awaiting_payment' || !trialSettings.onSale) {
      return response.untyped(errorResponse(409, 'trial_not_available', "The trial isn't available for this workspace."))
    }
    // Two tabs or a double click reuse the open unpaid order.
    const open = [...record.orders.values()].find((order) => order.kind === 'trial' && !order.paid)
    const plan = mockPlanById(MOCK_TRIAL_PLAN_ID)!
    const amountPaise = trialPrice(record).amount_paise
    const id = open?.orderId ?? orderId()
    record.orders.set(id, { kind: 'trial', provider: 'razorpay', orderId: id, plan, interval: 'monthly', paid: false, amountPaise })
    return response(200).json({
      provider: 'razorpay',
      payment_mode: 'one_time',
      name: site.name,
      description: `${site.name} ${trialSettings.days}-day trial of the ${plan.name} plan`,
      prefill: { name: ctx.user.full_name ?? '', email: record.profile.email || ctx.user.email },
      key_id: 'rzp_test_mock',
      subscription_id: null,
      order_id: id,
      payment_session_id: null,
      mode: null,
      amount_paise: amountPaise,
      terms: null,
    })
  }),

  http.post('/api/v1/billing/subscription/checkout/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json()) as Partial<Schemas['CheckoutRequest']>
    const cashfree = checkoutProvider === 'cashfree'
    if (body.promo_code?.trim()) return response.untyped(promoCodesUnavailable())
    if (body.payment_mode === 'one_time' && !cashfree) {
      return response.untyped(errorResponse(400, 'invalid', 'Plans are paid by auto-pay.', { payment_mode: ['Plans are paid by auto-pay.'] }))
    }
    const plan = activePlanById(String(body.plan_id ?? ''))
    const errors: Record<string, string[]> = {}
    if (!plan) errors.plan_id = ['Unknown plan.']
    if (body.interval !== 'monthly' && body.interval !== 'annual') errors.interval = [`"${String(body.interval)}" is not a valid choice.`]
    if (Object.keys(errors).length || !plan || !body.interval) return response.untyped(validationError(errors))
    const interval = body.interval
    const price = priceFor(plan, interval)
    if (price === null) return response.untyped(errorResponse(409, 'plan_unavailable', "This plan can't be bought right now."))
    if (!isComplete(record.profile) || (cashfree && !record.profile.phone)) {
      return response.untyped(
        errorResponse(
          409,
          'billing_profile_required',
          cashfree ? 'Add your billing details, including a phone number, before subscribing.' : 'Add your billing details before subscribing.',
        ),
      )
    }
    const { subscription } = record
    const common = {
      name: site.name,
      description: `${plan.name} plan, billed ${interval}`,
      prefill: { name: ctx.user.full_name ?? '', email: record.profile.email || ctx.user.email },
    }
    if (cashfree) {
      // Unchanged one-time orders; not reachable from the UI while Razorpay is the gateway.
      if (subscription.status === 'active' && subscription.payment_mode === 'autopay') {
        return response.untyped(errorResponse(409, 'subscription_active', 'You already have an active subscription.'))
      }
      const id = `upc_${uuid().replace(/-/g, '')}`
      const amountPaise = taxes(price, record.profile.state_code).total_paise
      record.orders.set(id, { kind: 'plan', provider: 'cashfree', orderId: id, plan, interval, paid: false, amountPaise })
      return response(200).json({
        provider: 'cashfree',
        payment_mode: 'one_time',
        ...common,
        key_id: null,
        subscription_id: null,
        order_id: id,
        payment_session_id: `session_mock${uuid().replace(/-/g, '')}`,
        mode: 'sandbox',
        amount_paise: amountPaise,
        terms: null,
      })
    }
    const periodEnd = subscription.current_period_end
    if (subscription.status === 'active' && subscription.payment_mode === 'autopay' && !subscription.cancel_at_period_end) {
      const until = periodEnd ? ` You keep it until ${new Date(periodEnd).toDateString()}, then your new plan starts with no gap.` : ''
      return response.untyped(
        errorResponse(409, 'subscription_active', `To change your plan, first cancel your current plan in Billing.${until}`),
      )
    }
    // A paid period that runs on (cancelled auto-pay, or prepaid): the new plan starts when it ends.
    const startsAt = subscription.status === 'active' && periodEnd && Date.parse(periodEnd) > Date.now() ? periodEnd : null
    const offer = !startsAt && interval === 'monthly' ? firstMonthOffer(record, plan) : null
    const recurringPaise = taxes(price, record.profile.state_code).total_paise
    const checkout: AutopayCheckout = {
      subscriptionId: `sub_mock${uuid().replace(/-/g, '').slice(0, 14)}`,
      plan,
      interval,
      listPaise: price,
      discountPercent: offer?.discount_percent ?? null,
      firstChargePaise: offer ? offer.first_charge_paise : startsAt ? 0 : recurringPaise,
      recurringPaise,
      nextChargeAt: offer ? offer.first_period_end : (startsAt ?? addPeriod(new Date(), interval).toISOString()),
      startsAt,
    }
    record.checkout = checkout
    const terms: CheckoutTerms = {
      amount_today_paise: checkout.firstChargePaise,
      next_charge_at: checkout.nextChargeAt,
      next_charge_paise: recurringPaise,
      interval,
      discount_percent: checkout.discountPercent,
      cancel_hint: cancelHint(interval),
      note: startsAt ? 'Razorpay may place a small refundable check to approve the mandate.' : null,
    }
    return response(200).json({
      provider: 'razorpay',
      payment_mode: 'autopay',
      ...common,
      description: offer ? `${plan.name} plan, first month at ${offer.discount_percent}% off` : common.description,
      key_id: 'rzp_test_mock',
      subscription_id: checkout.subscriptionId,
      order_id: null,
      payment_session_id: null,
      mode: null,
      amount_paise: null,
      terms,
    })
  }),

  http.post('/api/v1/billing/subscription/verify/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json()) as Partial<Schemas['CheckoutVerifyRequest']>
    if (body.order_id !== undefined) {
      const order = record.orders.get(body.order_id)
      if (!order || order.provider !== 'cashfree') return response.untyped(verificationFailed())
      // Verify is idempotent: an order that was already paid returns the subscription unchanged.
      if (!order.paid) fulfilPlanOrder(record, order)
      return response(200).json(present(record))
    }
    if (body.razorpay_order_id !== undefined) {
      const order = record.orders.get(body.razorpay_order_id)
      if (!order || order.provider !== 'razorpay' || !body.razorpay_payment_id || !body.razorpay_signature) {
        return response.untyped(verificationFailed())
      }
      if (!order.paid) {
        if (order.kind === 'trial') fulfilTrial(record, order)
        else fulfilPlanOrder(record, order)
      }
      return response(200).json(present(record))
    }
    const checkout = record.checkout
    if (!checkout || body.razorpay_subscription_id !== checkout.subscriptionId || !body.razorpay_payment_id || !body.razorpay_signature) {
      return response.untyped(verificationFailed())
    }
    if (checkout.discountPercent !== null) {
      confirmOffer(record, checkout)
    } else if (checkout.startsAt) {
      // Approved now; the plan starts (and is first charged) when the current paid period ends.
      record.scheduled = checkout
      record.checkout = null
    } else {
      record.subscription = { ...record.subscription, plan: checkout.plan, interval: checkout.interval, status: 'pending' }
      record.activateAt = Date.now() + ACTIVATION_DELAY_MS
    }
    return response(200).json(present(record))
  }),

  http.post('/api/v1/billing/subscription/cancel/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json().catch(() => ({}))) as Partial<Schemas['CancelSubscriptionRequest']>
    const { subscription } = record
    if (subscription.status !== 'active' && subscription.status !== 'halted') {
      return response.untyped(errorResponse(409, 'conflict', "There's no active subscription to cancel."))
    }
    // In the offer month the mandate is cancelled at once and the paid month runs to its end.
    const offerMonth = subscription.payment_mode === 'autopay' && record.offerPeriodEnd !== null && record.offerPeriodEnd === subscription.current_period_end
    record.subscription =
      body.at_period_end === false && !offerMonth
        ? { ...subscription, status: 'cancelled', cancel_at_period_end: false, current_period_end: nowIso() }
        : { ...subscription, cancel_at_period_end: true }
    return response(200).json(present(record))
  }),

  http.get('/api/v1/billing/billing-profile/', ({ request, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    return response(200).json(recordFor(ctx.workspace.id).profile)
  }),

  http.patch('/api/v1/billing/billing-profile/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json()) as Schemas['PatchedBillingProfileRequest']
    const next: Profile = { ...record.profile }
    for (const key of Object.keys(emptyProfile) as (keyof Profile)[]) {
      const value = body[key]
      if (typeof value === 'string') next[key] = value.trim()
    }
    next.gstin = next.gstin.replace(/\s+/g, '').toUpperCase()
    next.phone = next.phone ? toE164(next.phone) : ''
    const errors = profileErrors(next)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    record.profile = next
    return response(200).json(next)
  }),

  http.get('/api/v1/billing/invoices/', ({ request, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    settle(record)
    return response(200).json(paginate(request, record.invoices))
  }),

  http.get('/api/v1/billing/invoices/{id}/pdf/', ({ request, params, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const invoice = recordFor(ctx.workspace.id).invoices.find((item) => item.id === params.id)
    if (!invoice) return response.untyped(notFound())
    const filename = `${invoice.number.replaceAll('/', '-')}.pdf`
    return response.untyped(
      new Response(`%PDF-1.4
% Mock invoice ${invoice.number}
%%EOF
`, {
        headers: { 'Content-Type': 'application/pdf', 'Content-Disposition': `attachment; filename="${filename}"` },
      }),
    )
  }),

  http.get('/api/v1/billing/usage/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const { subscription } = recordFor(ctx.workspace.id)
    const { limits } = subscription.plan
    const awaiting = subscription.status === 'awaiting_payment'
    const members = db.memberships.filter((membership) => membership.workspace_id === ctx.workspace.id).length
    const numbers = phoneNumbersFor(ctx.workspace.id).length
    const contacts = ctx.workspace.id === ids.sharmaSweets ? 48 : 0
    // Before payment: one WhatsApp number may be connected; other limits are the current usage.
    return response(200).json({
      metrics: [
        { key: 'whatsapp_numbers', used: numbers, limit: awaiting ? 1 : limits.whatsapp_numbers },
        { key: 'members', used: members, limit: awaiting ? members : limits.members },
        { key: 'contacts', used: contacts, limit: awaiting ? contacts : limits.contacts },
      ],
    })
  }),
]
