import { isApiError } from '../../../api/errors'
import type { Schemas } from '../../../api/types'
import { actionErrorMessage } from '../settings/ui/hooks'
import type { Subscription } from './plans'

export type PromoCodeQuote = Schemas['PromoCodeQuote']
export type PromoCodePlanQuote = PromoCodeQuote['plans'][number]

/**
 * Codes are for a workspace's first payment, paid once on Razorpay. The server has the last word; this
 * only decides whether the dashboard offers the field.
 */
export function canUsePromoCode(subscription: Subscription | undefined): boolean {
  // `pending` isn't excluded: an abandoned auto-pay checkout leaves a trial pending without a provider.
  return subscription?.checkout_provider === 'razorpay' && subscription.provider === null && subscription.status !== 'active'
}

const refusals: Record<string, string> = {
  promo_code_invalid: "This code isn't valid.",
  // The check endpoint's own validation (a malformed body) says no more than that either.
  invalid: "This code isn't valid.",
  promo_code_not_applicable: 'Promo codes only work when you pay once for a month.',
  promo_code_expired: 'This code has expired.',
  promo_code_already_used: 'This workspace has already used a promo code. Each workspace can use only one.',
  promo_code_new_customers_only: "Promo codes are only for a workspace's first payment, and this workspace has paid before.",
  promo_code_used_up: 'This code has reached its limit and can no longer be used.',
  promo_code_wrong_plan: "This code doesn't work for any plan you can buy right now.",
}

/** Why the check endpoint turned a code down, in plain words. */
export function promoErrorText(error: unknown): string {
  if (isApiError(error)) {
    if (error.status === 429) return 'Too many tries. Please try again in a minute.'
    if (refusals[error.code]) return refusals[error.code]
  }
  return actionErrorMessage(error)
}

/** Why checkout refused a code that was applied earlier; the page is back on full prices by then. */
export function promoRefusedText(error: unknown, planName: string): string {
  const reason = isApiError(error, 'promo_code_wrong_plan') ? `This code doesn't work for the ${planName} plan.` : promoErrorText(error)
  return `${reason} You haven't been charged, and the prices below are full prices again.`
}

export function isPromoRefusal(error: unknown): boolean {
  return isApiError(error) && error.code.startsWith('promo_code_')
}

/**
 * Router state that carries the applied code through the billing details form and back. It lives in the
 * tab's history entry only; the plans page checks the code again when it gets it back.
 */
export type PromoRouteState = { promoCode: string }

export function promoCodeFromState(state: unknown): string | null {
  if (typeof state !== 'object' || state === null || !('promoCode' in state)) return null
  return typeof state.promoCode === 'string' && state.promoCode ? state.promoCode : null
}
