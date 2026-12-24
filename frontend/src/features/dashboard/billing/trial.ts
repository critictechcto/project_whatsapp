import type { Schemas } from '../../../api/types'
import type { Subscription } from './plans'

/**
 * The paid trial and the first-month offer (docs/contracts/billing-paid-trial.md). Every amount, day
 * count and percent comes from the API; nothing here is a price.
 */

export type TrialOffer = Schemas['TrialOffer']
export type CheckoutTerms = Schemas['CheckoutTerms']
export type FirstMonthOffer = Schemas['FirstMonthOffer']

/** UPI AutoPay mandates are capped at ₹15,000 (a limit set by NPCI and Razorpay, not a price). */
export const UPI_AUTOPAY_LIMIT_PAISE = 15_000_00

/** True while the workspace hasn't paid for the trial or a plan yet. */
export function isAwaitingPayment(subscription: Pick<Subscription, 'status'> | undefined): boolean {
  return subscription?.status === 'awaiting_payment'
}

/** Statuses whose access has ended (docs/contracts/billing-paid-trial.md, "When access ends"). */
const ACCESS_ENDED: ReadonlySet<string> = new Set(['halted', 'cancelled', 'expired'])

/** Why nothing can be sent: before the first payment, or once the plan has ended. */
export type SendBlockReason = 'trial_required' | 'plan_ended'

/**
 * Why the workspace can't send, or null when it can: `send_block_reason` from the API, with the
 * status as a fallback for a response without it. Unknown (not loaded) counts as allowed; the API
 * still refuses with 409 `trial_required` / `plan_ended`.
 */
export function sendBlockReason(
  subscription: Pick<Subscription, 'status' | 'can_send' | 'send_block_reason'> | undefined,
): SendBlockReason | null {
  if (!subscription) return null
  if (subscription.send_block_reason !== undefined) return subscription.send_block_reason ?? null
  if (subscription.can_send === true) return null
  if (isAwaitingPayment(subscription)) return 'trial_required'
  return ACCESS_ENDED.has(subscription.status) ? 'plan_ended' : null
}

/** Whether the workspace may send messages (see `sendBlockReason`). */
export function canSend(subscription: Pick<Subscription, 'status' | 'can_send' | 'send_block_reason'> | undefined): boolean {
  if (!subscription) return true
  if (typeof subscription.can_send === 'boolean') return subscription.can_send
  return sendBlockReason(subscription) === null
}

/**
 * What the auto-pay mandate allows for a recurring amount. Above the UPI AutoPay limit only cards
 * work, and banks ask for approval on each such charge. Below it, Razorpay offers what the account
 * has switched on; nothing is promised about silent renewal.
 */
export function upiNote(recurringPaise: number): string {
  if (recurringPaise > UPI_AUTOPAY_LIMIT_PAISE) {
    return "This charge is above ₹15,000, so UPI AutoPay can't be used. Pay by card; your bank may ask you to approve each charge."
  }
  return 'Razorpay shows the auto-pay methods available to you, such as UPI AutoPay or a card. Your bank or UPI app may ask you to approve charges.'
}

/** The first-month price for a list price ("₹999.50 instead of ₹1,999"), with the backend's rounding. */
/** The discount in paise: list × percent / 100 rounded half up, as the backend (promo_codes.discount_for). */
export function offerDiscount(listPaise: number, percent: number): number {
  return Math.floor((listPaise * percent + 50) / 100)
}

export function offerSubtotal(listPaise: number, percent: number): number {
  return listPaise - offerDiscount(listPaise, percent)
}

/** Why the trial can't be bought, in plain words, or null when it can (or the reason is unknown). */
export function trialUnavailableText(offer: TrialOffer | undefined): string | null {
  switch (offer?.trial_unavailable_reason) {
    case 'already_used':
      return 'This business has already used its trial. Choose a plan to start sending messages.'
    case 'not_on_sale':
      return "The trial isn't available right now. Choose a plan to start sending messages."
    default:
      return null
  }
}

/** Date `days` after `from` (the trial end if bought now), as an ISO string. */
export function addDays(days: number, from: number = Date.now()): string {
  return new Date(from + days * 86_400_000).toISOString()
}

/** The discounted first month of an offer checkout: what was paid and at what discount. */
export type OfferMonth = { percent: number; paidPaise: number }

/** The running period is the discounted first month (`Subscription.offer_month`); null otherwise. */
export function offerMonthOf(subscription: Subscription): OfferMonth | null {
  const offer = subscription.offer_month
  return offer ? { percent: offer.discount_percent, paidPaise: offer.paid_paise } : null
}
