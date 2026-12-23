import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { api, unwrap } from '../../../api/client'
import { isApiError } from '../../../api/errors'
import { useToast } from '../../../components/app'
import { openRazorpayCheckout } from '../../../lib/integrations/razorpay'
import { useWorkspace } from '../../../lib/workspace'
import type { Subscription } from './plans'
import { billingKeys, subscriptionKey } from './queries'
import { paymentErrorMessage } from './useCheckout'

export type TrialCheckoutStage = 'idle' | 'creating' | 'paying' | 'verifying' | 'done'

/**
 * Buys the paid trial: `POST trial/checkout/` (a Razorpay order) → Razorpay Checkout in order mode →
 * the shared `subscription/verify/`. Errors stay in the dialog (`error`) so the owner can retry; a
 * missing billing profile sends them to the billing details form, which returns to Billing and
 * reopens the dialog.
 */
export function useTrialCheckout({ onLeave }: { onLeave?: () => void } = {}) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { toast } = useToast()
  const [stage, setStage] = useState<TrialCheckoutStage>('idle')
  const [error, setError] = useState<string | null>(null)
  const [subscription, setSubscription] = useState<Subscription | null>(null)

  function applied(updated: Subscription) {
    queryClient.setQueryData(subscriptionKey(workspaceId), updated)
    // Plans now carry the first-month offer; usage and invoices change too.
    void queryClient.invalidateQueries({ queryKey: billingKeys.all(workspaceId), predicate: (query) => query.queryKey[3] !== 'subscription' })
    setSubscription(updated)
    setStage('done')
  }

  async function refreshed(): Promise<Subscription | undefined> {
    const updated = await unwrap(api.GET('/api/v1/billing/subscription/')).catch(() => undefined)
    if (updated) queryClient.setQueryData(subscriptionKey(workspaceId), updated)
    return updated
  }

  async function start() {
    setError(null)
    setStage('creating')
    let session
    try {
      session = await unwrap(api.POST('/api/v1/billing/trial/checkout/'))
    } catch (failure) {
      setStage('idle')
      if (isApiError(failure, 'billing_profile_required')) {
        toast({ title: 'Add your billing details first', description: 'Invoices need your legal name, address and GSTIN if you have one.', tone: 'info' })
        // The dialog closes; the billing details form reopens it after saving.
        onLeave?.()
        navigate(`/app/w/${workspaceId}/billing/profile?next=trial`)
        return
      }
      if (isApiError(failure, 'already_paid')) {
        const updated = await refreshed()
        if (updated) applied(updated)
        return
      }
      if (isApiError(failure, 'trial_already_used') || isApiError(failure, 'trial_not_available')) void refreshed()
      setError(paymentErrorMessage(failure))
      return
    }
    setStage('paying')
    try {
      const result = await openRazorpayCheckout(session)
      setStage('verifying')
      applied(await unwrap(api.POST('/api/v1/billing/subscription/verify/', { body: result })))
    } catch (failure) {
      setStage('idle')
      setError(paymentErrorMessage(failure))
    }
  }

  function reset() {
    setStage('idle')
    setError(null)
    setSubscription(null)
  }

  return { start, reset, stage, error, subscription }
}
