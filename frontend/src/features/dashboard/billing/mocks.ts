import type { Schemas } from '../../../api/types'
import { site } from '../../../config/site'
import { db } from '../../../mocks/db'
import { MOCK_TRIAL_PLAN_ID, mockMetaRates, mockPlanById, mockPlans } from '../../../mocks/plans'
import { daysAgo, ids } from '../../../mocks/seed'
import { authorize, errorResponse, http, mockDelay, notFound, nowIso, paginate, uuid, validationError } from '../../../mocks/utils'
import type { AreaMockHandlers } from '../registry/types'
import { phoneNumbersFor } from '../whatsapp/mockState'
import { GST_STATES, GSTIN_PATTERN, normalizePhone, PHONE_PATTERN } from './gst'

/**
 * Billing handlers. New checkouts use `checkoutProvider` (Razorpay by default, like the backend's
 * `BILLING_PROVIDER`):
 * - Razorpay `payment_mode: 'autopay'` (the default): checkout returns a subscription session; verify
 *   marks the subscription `pending` and it turns `active` a few seconds later (like the Razorpay
 *   webhook), adding a GST invoice.
 * - Razorpay `payment_mode: 'one_time'`, and every Cashfree checkout: checkout returns an order
 *   session; verify (`razorpay_order_id`, or `order_id` for Cashfree) pays it at once, starting or
 *   extending a prepaid period and adding a GST invoice.
 * Switching: an active auto-pay plan can't buy anything (409 `subscription_active`); an active
 * one-time plan can pay once again (renew or change plan) but can't switch to auto-pay until it ends.
 *
 * Promo codes (docs/contracts/billing-promo-codes.md) lower one month paid once on Razorpay, for a
 * workspace that has never paid. `MOCK_PROMO_CODES` lists the demo codes; they exist only here. Uses are
 * counted when a discounted order is paid; the 30-minute holds and the throttle aren't simulated.
 */

type Plan = Schemas['Plan']
type Subscription = Schemas['Subscription']
type Profile = Schemas['BillingProfile']
type Invoice = Schemas['Invoice']
type Interval = Schemas['BillingIntervalEnum']
type Provider = Schemas['PaymentProviderEnum']
type PaymentMode = NonNullable<Subscription['payment_mode']>

/** Mock supplier state (Karnataka): same-state customers get CGST + SGST, others IGST. */
const SUPPLIER_STATE = '29'
const ACTIVATION_DELAY_MS = 6000
const DAY_MS = 86_400_000

let checkoutProvider: Provider = 'razorpay'

/** Test hook: which gateway new checkouts use (the backend's `BILLING_PROVIDER`). */
export function setMockCheckoutProvider(provider: Provider) {
  checkoutProvider = provider
}

/** Plans a checkout may buy: only the active ones (legacy plans left checkout). */
const activePlanById = (id: string) => mockPlans.find((plan) => plan.id === id)

type RazorpayCheckout = { provider: 'razorpay'; subscriptionId: string; plan: Plan; interval: Interval }
/** A one-time payment: a Razorpay order (`order_…`) or a Cashfree order (`upc_…`). */
type PrepaidOrder = { provider: Provider; orderId: string; plan: Plan; interval: Interval; paid: boolean; promo: AppliedPromo | null }

type MockPromoCode = {
  percentOff: number
  /** Plan ids; empty = every active plan. */
  plans: string[]
  validUntil: string | null
  maxUses: number | null
  uses: number
  active: boolean
}
type AppliedPromo = { code: string; listPaise: number; discountPaise: number }

/** Mock-only codes, for trying each outcome in mock mode and in tests. */
export const MOCK_PROMO_CODES = {
  allPlans: 'MOCK-ALL',
  sellerOnly: 'MOCK-SELLER',
  expired: 'MOCK-EXPIRED',
  usedUp: 'MOCK-FULL',
} as const

function buildPromoCodes(): Map<string, MockPromoCode> {
  const base: MockPromoCode = { percentOff: 20, plans: [], validUntil: null, maxUses: null, uses: 0, active: true }
  return new Map([
    [MOCK_PROMO_CODES.allPlans, base],
    [MOCK_PROMO_CODES.sellerOnly, { ...base, percentOff: 15, plans: ['seller'] }],
    [MOCK_PROMO_CODES.expired, { ...base, validUntil: daysAgo(1) }],
    [MOCK_PROMO_CODES.usedUp, { ...base, maxUses: 50, uses: 50 }],
  ])
}

type BillingRecord = {
  subscription: Subscription
  profile: Profile
  invoices: Invoice[]
  checkout: RazorpayCheckout | null
  orders: Map<string, PrepaidOrder>
  activateAt: number | null
  /** A workspace can use one promo code, once. */
  usedPromoCode: boolean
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

function trial(endsAt: string): Subscription {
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
    auto_renews: false,
    gst_rate_percent: site.gstRate,
    checkout_provider: checkoutProvider,
  }
}

/** Razorpay subscriptions bill by calendar month or year. */
function addPeriod(start: Date, interval: Interval): Date {
  const end = new Date(start)
  if (interval === 'annual') end.setFullYear(end.getFullYear() + 1)
  else end.setMonth(end.getMonth() + 1)
  return end
}

/** Cashfree prepaid periods are 30 or 365 days (docs/contracts/billing-cashfree.md). */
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

function makeInvoice(
  number: number,
  price: number,
  stateCode: string,
  issuedAt: string,
  periodStart: string,
  periodEnd: string,
  promo: AppliedPromo | null = null,
): Invoice {
  const id = uuid()
  const subtotal = price - (promo?.discountPaise ?? 0)
  return {
    id,
    number: `UPC/2026-27/${String(number).padStart(6, '0')}`,
    status: 'paid',
    issued_at: issuedAt,
    period_start: periodStart,
    period_end: periodEnd,
    list_price_paise: promo?.listPaise ?? null,
    discount_paise: promo?.discountPaise ?? 0,
    promo_code: promo?.code ?? '',
    subtotal_paise: subtotal,
    ...taxes(subtotal, stateCode),
    download_url: `/api/v1/billing/invoices/${id}/pdf/`,
  }
}

function build(): Map<string, BillingRecord> {
  invoiceSequence = 142
  const records = new Map<string, BillingRecord>()
  records.set(ids.sharmaSweets, {
    subscription: trial(new Date(Date.now() + 9 * DAY_MS).toISOString()),
    profile: { ...emptyProfile },
    invoices: [],
    checkout: null,
    orders: new Map(),
    activateAt: null,
    usedPromoCode: false,
  })
  // Kaveri is still on the retired Starter plan, paid once for a year.
  const starter = mockPlanById('starter')!
  records.set(ids.kaveriClinic, {
    subscription: {
      plan: starter,
      status: 'active',
      interval: 'annual',
      trial_ends_at: null,
      current_period_start: daysAgo(40),
      current_period_end: daysAgo(-325),
      cancel_at_period_end: false,
      provider: 'cashfree',
      payment_mode: 'one_time',
      auto_renews: false,
      gst_rate_percent: site.gstRate,
      checkout_provider: checkoutProvider,
    },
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
    checkout: null,
    orders: new Map(),
    activateAt: null,
    usedPromoCode: false,
  })
  return records
}

let snapshot: unknown = null
let records = build()
let promoCodes = buildPromoCodes()

/** Starts over whenever the mock database was reset. */
function syncWithDb() {
  if (snapshot === db.users) return
  snapshot = db.users
  records = build()
  promoCodes = buildPromoCodes()
}

function recordFor(workspaceId: string): BillingRecord {
  syncWithDb()
  let record = records.get(workspaceId)
  if (!record) {
    const workspace = db.workspaces.find((candidate) => candidate.id === workspaceId)
    const created = workspace ? new Date(workspace.created_at).getTime() : Date.now()
    record = {
      subscription: trial(new Date(created + site.trialDays * DAY_MS).toISOString()),
      profile: { ...emptyProfile },
      invoices: [],
      checkout: null,
      orders: new Map(),
      activateAt: null,
      usedPromoCode: false,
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

/** Test hook: change a mock promo code, e.g. let it expire between applying it and paying. */
export function setMockPromoCode(code: string, changes: Partial<MockPromoCode>) {
  syncWithDb()
  const current = promoCodes.get(code)
  if (!current) throw new Error(`Unknown mock promo code ${code}`)
  promoCodes.set(code, { ...current, ...changes })
}

const promoRefusals = {
  promo_code_invalid: "This promo code isn't valid.",
  promo_code_not_applicable: 'Promo codes only work when you pay once for a month.',
  promo_code_expired: 'This promo code has expired.',
  promo_code_already_used: 'This workspace has already used a promo code.',
  promo_code_new_customers_only: 'Promo codes are for new customers.',
  promo_code_used_up: 'This promo code has been used up.',
  promo_code_wrong_plan: "This promo code isn't for this plan.",
} as const

const promoRefused = (code: keyof typeof promoRefusals) => errorResponse(409, code, promoRefusals[code])

/** What a code takes off a month of a plan, rounded half up to the paisa (before GST). */
function applyPromo(code: string, promo: MockPromoCode, plan: Plan): AppliedPromo {
  const listPaise = subtotalFor(plan, 'monthly')
  return { code, listPaise, discountPaise: Math.floor((listPaise * promo.percentOff + 50) / 100) }
}

const samePromo = (a: AppliedPromo | null, b: AppliedPromo) =>
  a?.code === b.code && a.listPaise === b.listPaise && a.discountPaise === b.discountPaise

/**
 * The contract's checks, in its order. `chosen` is what a checkout wants to buy; without it (the check
 * endpoint) the code must work for at least one plan.
 */
function resolvePromo(
  record: BillingRecord,
  input: unknown,
  chosen?: { plan: Plan; interval: Interval; paymentMode: PaymentMode },
): { code: string; promo: MockPromoCode; plans: Plan[] } | { refused: Response } {
  const code = String(input ?? '').normalize('NFKC').trim().toUpperCase()
  const promo = promoCodes.get(code)
  if (!promo?.active) return { refused: promoRefused('promo_code_invalid') }
  if (checkoutProvider !== 'razorpay' || (chosen && (chosen.interval !== 'monthly' || chosen.paymentMode !== 'one_time'))) {
    return { refused: promoRefused('promo_code_not_applicable') }
  }
  if (promo.validUntil && new Date(promo.validUntil).getTime() <= Date.now()) return { refused: promoRefused('promo_code_expired') }
  if (record.usedPromoCode) return { refused: promoRefused('promo_code_already_used') }
  if (record.subscription.provider !== null || record.invoices.length > 0) {
    return { refused: promoRefused('promo_code_new_customers_only') }
  }
  if (promo.maxUses !== null && promo.uses >= promo.maxUses) return { refused: promoRefused('promo_code_used_up') }
  const plans = (chosen ? [chosen.plan] : mockPlans).filter(
    (plan) => (promo.plans.length === 0 || promo.plans.includes(plan.id)) && priceFor(plan, 'monthly') !== null,
  )
  return plans.length ? { code, promo, plans } : { refused: promoRefused('promo_code_wrong_plan') }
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

/** The subscription as the API returns it: derived fields follow the current state. */
function present(subscription: Subscription): Subscription {
  return {
    ...subscription,
    auto_renews: subscription.payment_mode === 'autopay' && subscription.status === 'active' && !subscription.cancel_at_period_end,
    gst_rate_percent: site.gstRate,
    checkout_provider: checkoutProvider,
  }
}

/** Simulates the Razorpay `subscription.charged` webhook arriving after verify. */
function settle(record: BillingRecord) {
  if (record.subscription.status !== 'pending' || record.activateAt === null || Date.now() < record.activateAt || !record.checkout) return
  const { plan, interval } = record.checkout
  const start = new Date()
  const end = addPeriod(start, interval)
  record.subscription = {
    ...record.subscription,
    plan,
    status: 'active',
    interval,
    trial_ends_at: null,
    current_period_start: start.toISOString(),
    current_period_end: end.toISOString(),
    cancel_at_period_end: false,
    provider: 'razorpay',
    payment_mode: 'autopay',
  }
  invoiceSequence += 1
  record.invoices.unshift(
    makeInvoice(invoiceSequence, subtotalFor(plan, interval), record.profile.state_code, start.toISOString(), start.toISOString(), end.toISOString()),
  )
  record.checkout = null
  record.activateAt = null
}

/** Fulfils a paid one-time order: same plan while active extends from the current end, anything else starts now. */
function fulfil(record: BillingRecord, order: PrepaidOrder) {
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
    trial_ends_at: current.trial_ends_at,
    current_period_start: extend ? current.current_period_start : now.toISOString(),
    current_period_end: periodEnd.toISOString(),
    cancel_at_period_end: false,
    provider: order.provider,
    payment_mode: 'one_time',
  }
  invoiceSequence += 1
  record.invoices.unshift(
    makeInvoice(
      invoiceSequence,
      subtotalFor(order.plan, order.interval),
      record.profile.state_code,
      now.toISOString(),
      periodStart.toISOString(),
      periodEnd.toISOString(),
      order.promo,
    ),
  )
  order.paid = true
  const promo = order.promo && promoCodes.get(order.promo.code)
  if (order.promo && promo) {
    record.usedPromoCode = true
    promoCodes.set(order.promo.code, { ...promo, uses: promo.uses + 1 })
  }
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

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/billing/plans/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    return response(200).json(mockPlans)
  }),

  // Public: no auth and no workspace header (the landing pricing section reads it).
  http.get('/api/v1/billing/public-plans/', ({ response }) =>
    response(200).json({ gst_rate_percent: site.gstRate, plans: mockPlans, meta_rates: mockMetaRates }),
  ),

  http.get('/api/v1/billing/subscription/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    settle(record)
    return response(200).json(present(record.subscription))
  }),

  http.post('/api/v1/billing/promo-codes/check/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json()) as Partial<Schemas['PromoCodeCheckRequest']>
    const result = resolvePromo(record, body.code)
    if ('refused' in result) return response.untyped(result.refused)
    return response(200).json({
      code: result.code,
      percent_off: result.promo.percentOff,
      interval: 'monthly',
      payment_mode: 'one_time',
      plans: result.plans.map((plan) => {
        const { listPaise, discountPaise } = applyPromo(result.code, result.promo, plan)
        const price = listPaise - discountPaise
        return {
          plan_id: plan.id,
          list_price_paise: listPaise,
          discount_paise: discountPaise,
          price_paise: price,
          amount_paise: taxes(price, record.profile.state_code).total_paise,
        }
      }),
    })
  }),

  http.post('/api/v1/billing/subscription/checkout/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'owner')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = recordFor(ctx.workspace.id)
    const body = (await request.json()) as Partial<Schemas['CheckoutRequest']>
    const plan = activePlanById(String(body.plan_id ?? ''))
    const errors: Record<string, string[]> = {}
    if (!plan) errors.plan_id = ['Unknown plan.']
    if (body.interval !== 'monthly' && body.interval !== 'annual') errors.interval = [`"${String(body.interval)}" is not a valid choice.`]
    if (body.payment_mode !== undefined && body.payment_mode !== 'autopay' && body.payment_mode !== 'one_time') {
      errors.payment_mode = [`"${String(body.payment_mode)}" is not a valid choice.`]
    }
    if (Object.keys(errors).length || !plan || !body.interval) return response.untyped(validationError(errors))
    if (priceFor(plan, body.interval) === null) {
      return response.untyped(errorResponse(409, 'plan_unavailable', "This plan can't be bought right now."))
    }
    const cashfree = checkoutProvider === 'cashfree'
    const paymentMode: PaymentMode = cashfree ? 'one_time' : (body.payment_mode ?? 'autopay')
    if (!isComplete(record.profile) || (cashfree && !record.profile.phone)) {
      return response.untyped(
        errorResponse(
          409,
          'billing_profile_required',
          cashfree
            ? 'Add your billing details, including a phone number, before subscribing.'
            : 'Add your billing details before subscribing.',
        ),
      )
    }
    const { subscription } = record
    if (subscription.status === 'active' && subscription.payment_mode !== 'one_time') {
      return response.untyped(
        errorResponse(
          409,
          'subscription_active',
          paymentMode === 'one_time'
            ? 'Your plan renews by auto-pay. Cancel auto-pay first; you can pay once after the current period ends.'
            : 'You already have an active subscription.',
        ),
      )
    }
    if (subscription.status === 'active' && paymentMode === 'autopay') {
      return response.untyped(errorResponse(409, 'subscription_active', 'You can switch to auto-pay when your paid period ends.'))
    }
    let promo: AppliedPromo | null = null
    if (body.promo_code?.trim()) {
      const result = resolvePromo(record, body.promo_code, { plan, interval: body.interval, paymentMode })
      if ('refused' in result) return response.untyped(result.refused)
      promo = applyPromo(result.code, result.promo, plan)
    }
    const common = {
      name: site.name,
      description: `${plan.name} plan, ${promo ? `one month with code ${promo.code}` : `billed ${body.interval}`}`,
      prefill: { name: ctx.user.full_name ?? '', email: record.profile.email || ctx.user.email },
    }
    const amountPaise = taxes(subtotalFor(plan, body.interval) - (promo?.discountPaise ?? 0), record.profile.state_code).total_paise
    if (cashfree) {
      const orderId = `upc_${uuid().replace(/-/g, '')}`
      record.orders.set(orderId, { provider: 'cashfree', orderId, plan, interval: body.interval, paid: false, promo: null })
      return response(200).json({
        provider: 'cashfree',
        payment_mode: 'one_time',
        ...common,
        key_id: null,
        subscription_id: null,
        order_id: orderId,
        payment_session_id: `session_mock${uuid().replace(/-/g, '')}`,
        mode: 'sandbox',
        amount_paise: amountPaise,
      })
    }
    if (paymentMode === 'one_time') {
      const reusable =
        promo && [...record.orders.values()].find((order) => !order.paid && order.plan.id === plan.id && samePromo(order.promo, promo))
      const orderId = reusable ? reusable.orderId : `order_mock${uuid().replace(/-/g, '').slice(0, 14)}`
      record.orders.set(orderId, { provider: 'razorpay', orderId, plan, interval: body.interval, paid: false, promo })
      return response(200).json({
        provider: 'razorpay',
        payment_mode: 'one_time',
        ...common,
        key_id: 'rzp_test_mock',
        subscription_id: null,
        order_id: orderId,
        payment_session_id: null,
        mode: null,
        amount_paise: amountPaise,
      })
    }
    const subscriptionId = `sub_mock${uuid().replace(/-/g, '').slice(0, 14)}`
    record.checkout = { provider: 'razorpay', subscriptionId, plan, interval: body.interval }
    return response(200).json({
      provider: 'razorpay',
      payment_mode: 'autopay',
      ...common,
      key_id: 'rzp_test_mock',
      subscription_id: subscriptionId,
      order_id: null,
      payment_session_id: null,
      mode: null,
      amount_paise: null,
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
      if (!order.paid) fulfil(record, order)
      return response(200).json(present(record.subscription))
    }
    if (body.razorpay_order_id !== undefined) {
      const order = record.orders.get(body.razorpay_order_id)
      if (!order || order.provider !== 'razorpay' || !body.razorpay_payment_id || !body.razorpay_signature) {
        return response.untyped(verificationFailed())
      }
      // Verify is idempotent: an order that was already paid returns the subscription unchanged.
      if (!order.paid) fulfil(record, order)
      return response(200).json(present(record.subscription))
    }
    if (
      !record.checkout ||
      body.razorpay_subscription_id !== record.checkout.subscriptionId ||
      !body.razorpay_payment_id ||
      !body.razorpay_signature
    ) {
      return response.untyped(verificationFailed())
    }
    record.subscription = { ...record.subscription, plan: record.checkout.plan, interval: record.checkout.interval, status: 'pending' }
    record.activateAt = Date.now() + ACTIVATION_DELAY_MS
    return response(200).json(present(record.subscription))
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
    record.subscription =
      body.at_period_end === false
        ? { ...subscription, status: 'cancelled', cancel_at_period_end: false, current_period_end: nowIso() }
        : { ...subscription, cancel_at_period_end: true }
    return response(200).json(present(record.subscription))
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
    const { limits } = recordFor(ctx.workspace.id).subscription.plan
    const members = db.memberships.filter((membership) => membership.workspace_id === ctx.workspace.id).length
    return response(200).json({
      metrics: [
        { key: 'whatsapp_numbers', used: phoneNumbersFor(ctx.workspace.id).length, limit: limits.whatsapp_numbers },
        { key: 'members', used: members, limit: limits.members },
        { key: 'contacts', used: ctx.workspace.id === ids.sharmaSweets ? 48 : 0, limit: limits.contacts },
      ],
    })
  }),
]
