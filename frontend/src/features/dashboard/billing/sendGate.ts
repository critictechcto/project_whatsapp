import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext } from 'react'
import { isApiError } from '../../../api/errors'
import { useWorkspace } from '../../../lib/workspace'
import { formatPlanPrice } from './money'
import type { Subscription } from './plans'
import { subscriptionKey, useSubscription } from './queries'
import { canSend, sendBlockReason } from './trial'

/**
 * The sending gate (docs/contracts/billing-paid-trial.md, "Dashboard" and "When access ends"):
 * nothing can be sent until the trial or a plan is paid (`trial_required`; the store is off and
 * connecting WhatsApp stays available) and once the plan has ended (`plan_ended`; the inbox,
 * contacts and billing stay available). The subscription refetches on focus and after checkout,
 * so the gate lifts without a new login.
 */

/** Whether sending is blocked for this workspace and why, from the subscription. */
export function useSendGate() {
  const subscription = useSubscription()
  const data = subscription.data
  return { blocked: data ? !canSend(data) : false, reason: data ? sendBlockReason(data) : null, subscription: data }
}

/**
 * Fallback for a stale subscription: a 409 `trial_required` or `plan_ended` from a send (e.g. the
 * plan ended while a chat was open) refreshes the subscription, which turns the gate on. Returns
 * true when the error was one of those refusals.
 */
export function useTrialRequiredFallback() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  return useCallback(
    (error: unknown): boolean => {
      if (!isApiError(error, 'trial_required') && !isApiError(error, 'plan_ended')) return false
      void queryClient.invalidateQueries({ queryKey: subscriptionKey(workspaceId) })
      return true
    },
    [queryClient, workspaceId],
  )
}

/** "Start your N-day trial for ₹X" with the API's numbers, or price-free copy when they're unknown. */
export function trialHeadline(subscription: Subscription | undefined): string {
  const trial = subscription?.trial_offer?.trial
  return trial ? `Start your ${trial.days}-day trial for ${formatPlanPrice(trial.price_paise)}` : 'Start your trial'
}

/** Opens the one trial checkout dialog of the shell (`TrialCheckoutProvider`). */
export const TrialCheckoutContext = createContext<{ open: () => void } | null>(null)

export function useTrialCheckoutDialog() {
  return useContext(TrialCheckoutContext)
}
