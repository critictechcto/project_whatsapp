import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext } from 'react'
import { isApiError } from '../../../api/errors'
import { useWorkspace } from '../../../lib/workspace'
import { formatPlanPrice } from './money'
import type { Subscription } from './plans'
import { subscriptionKey, useSubscription } from './queries'
import { canSend } from './trial'

/**
 * The `awaiting_payment` gate (docs/contracts/billing-paid-trial.md, "Dashboard"): until the trial or
 * a plan is paid, nothing can be sent and the store is off. Connecting WhatsApp stays available.
 */

/** Whether sending is blocked for this workspace, from `can_send` (falls back to the status). */
export function useSendGate() {
  const subscription = useSubscription()
  const data = subscription.data
  return { blocked: data ? !canSend(data) : false, subscription: data }
}

/**
 * Fallback for a stale subscription: a 409 `trial_required` from a send refreshes the subscription,
 * which turns the gate on. Returns true when the error was that refusal.
 */
export function useTrialRequiredFallback() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  return useCallback(
    (error: unknown): boolean => {
      if (!isApiError(error, 'trial_required')) return false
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
