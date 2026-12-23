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

/**
 * Whether the workspace may send messages: `can_send` from the API, with the status as a fallback
 * for a response without it. Unknown (not loaded) counts as allowed; the API still refuses with 409
 * `trial_required`.
 */
export function canSend(subscription: Pick<Subscription, 'status' | 'can_send'> | undefined): boolean {
  if (!subscription) return true
  if (typeof subscription.can_send === 'boolean') return subscription.can_send
  return !isAwaitingPayment(subscription)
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

/** "₹999.50 instead of ₹1,999"-style offer price for a list price: the contract's rounding (`list × percent // 100`). */
export function offerSubtotal(listPaise: number, percent: number): number {
  return listPaise - Math.floor((listPaise * percent) / 100)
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

/** The first month of an offer checkout: what was paid and at what discount (from its invoice). */
export type OfferMonth = { percent: number; paidPaise: number; listPaise: number }

/**
 * The running period is a discounted first month when the workspace used its offer and an invoice
 * with a discount covers the current period. Null otherwise (and for roles that can't read invoices).
 */
export function offerMonthOf(subscription: Subscription, invoices: readonly Schemas['Invoice'][]): OfferMonth | null {
  if (subscription.status !== 'active' || subscription.payment_mode !== 'autopay' || !subscription.trial_offer?.offer_used) return null
  const end = subscription.current_period_end
  if (!end) return null
  const sameDay = (iso: string | null) => Boolean(iso) && Math.abs(new Date(iso as string).getTime() - new Date(end).getTime()) < 86_400_000
  const invoice = invoices.find((item) => item.discount_paise > 0 && item.list_price_paise && sameDay(item.period_end))
  if (!invoice || !invoice.list_price_paise) return null
  return {
    percent: Math.round((invoice.discount_paise * 100) / invoice.list_price_paise),
    paidPaise: invoice.total_paise,
    listPaise: invoice.list_price_paise,
  }
}
