import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { api, unwrap } from '../../../api/client'
import { isApiError } from '../../../api/errors'
import type { Schemas } from '../../../api/types'
import { useToast } from '../../../components/app'
import { formatDate } from '../../../lib/datetime'
import { openCashfreeCheckout } from '../../../lib/integrations/cashfree'
import { CheckoutDismissed, openRazorpayCheckout } from '../../../lib/integrations/razorpay'
import { useWorkspace } from '../../../lib/workspace'
import { actionErrorMessage } from '../settings/ui/hooks'
import type { BillingInterval, Plan, Subscription } from './plans'
import { billingKeys, subscriptionKey } from './queries'
import type { CheckoutTerms } from './trial'

export type CheckoutStage = 'idle' | 'creating' | 'review' | 'paying' | 'verifying'
export type BillingProvider = Schemas['PaymentProviderEnum']
export type CheckoutSession = Schemas['CheckoutSession']

/** A plan checkout waiting for the owner to accept its terms before Razorpay opens. */
export type CheckoutReview = { session: CheckoutSession; plan: Plan; interval: BillingInterval; terms: CheckoutTerms }

export const providerNames: Record<BillingProvider, string> = { razorpay: 'Razorpay', cashfree: 'Cashfree' }

export function checkoutStageText(stage: Exclude<CheckoutStage, 'idle' | 'review'>, provider: BillingProvider = 'razorpay'): string {
  switch (stage) {
    case 'creating':
      return 'Starting checkout…'
    case 'paying':
      return `Complete the payment in the ${providerNames[provider]} window.`
    case 'verifying':
      return 'Confirming your payment…'
  }
}

/** Toasts for a verify call's outcome; shared by checkout and the `?cf_order_id=` return. */
export function useVerifyFeedback() {
  const { workspaceId, timeZone } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()

  function applied(subscription: Subscription, previous: Subscription | undefined, terms?: CheckoutTerms | null) {
    queryClient.setQueryData(subscriptionKey(workspaceId), subscription)
    void queryClient.invalidateQueries({
      queryKey: billingKeys.all(workspaceId),
      predicate: (query) => query.queryKey[3] !== 'subscription',
    })
    const renewed =
      previous?.status === 'active' && previous.plan.id === subscription.plan.id && previous.interval === subscription.interval
    if (terms && terms.amount_today_paise === 0) {
      // The new plan starts when the current one ends; nothing was charged today.
      toast({ title: 'Auto-pay is set up', description: `Your new plan starts on ${formatDate(terms.next_charge_at, timeZone)}.`, tone: 'success' })
    } else if (subscription.status !== 'active') {
      const provider = providerNames[subscription.provider ?? 'razorpay']
      toast({ title: 'Payment received', description: `We're confirming it with ${provider}. Your plan updates here shortly.`, tone: 'info' })
    } else if (renewed && subscription.payment_mode === 'one_time') {
      toast({
        title: 'Payment received',
        description: `Your ${subscription.plan.name} plan is paid until ${formatDate(subscription.current_period_end, timeZone)}.`,
        tone: 'success',
      })
    } else {
      toast({ title: `You're on the ${subscription.plan.name} plan`, tone: 'success' })
    }
  }

  /** True when the error was a verify outcome this handled. */
  function failed(error: unknown): boolean {
    if (isApiError(error, 'payment_not_completed')) {
      toast({ title: 'Payment not completed', description: "You haven't been charged.", tone: 'info' })
      return true
    }
    return false
  }

  return { applied, failed }
}

/** The message to show when Razorpay Checkout ends without a payment (closed, or a method unavailable). */
export function paymentErrorMessage(error: unknown): string {
  if (error instanceof CheckoutDismissed) return 'The Razorpay window was closed before paying. Nothing was charged.'
  if (isApiError(error, 'payment_not_completed')) return "The payment wasn't completed. You haven't been charged."
  // Razorpay's own description, e.g. when a payment method isn't available on this account.
  return actionErrorMessage(error)
}

/**
 * Plan checkout: create the session → show its terms (Razorpay auto-pay) → Razorpay Checkout in our
 * dialog (subscription mode) → verify. A missing billing profile sends the owner to the billing
 * details form, which returns to the plans page to resume. Cashfree sessions (no terms) still open
 * their checkout directly; that gateway isn't offered for new checkouts any more.
 */
export function useCheckout() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { toast } = useToast()
  const feedback = useVerifyFeedback()
  const [stage, setStage] = useState<CheckoutStage>('idle')
  const [planId, setPlanId] = useState<string | null>(null)
  const [provider, setProvider] = useState<BillingProvider>('razorpay')
  const [review, setReview] = useState<CheckoutReview | null>(null)
  const [payError, setPayError] = useState<string | null>(null)

  function reset() {
    setStage('idle')
    setPlanId(null)
    setReview(null)
    setPayError(null)
  }

  /** The server found an earlier payment: show the plan it bought instead of paying again. */
  async function showPaidPlan() {
    const subscription = await unwrap(api.GET('/api/v1/billing/subscription/')).catch(() => undefined)
    if (subscription) queryClient.setQueryData(subscriptionKey(workspaceId), subscription)
    void queryClient.invalidateQueries({
      queryKey: billingKeys.all(workspaceId),
      predicate: (query) => !subscription || query.queryKey[3] !== 'subscription',
    })
    toast({
      title: 'Your earlier payment went through',
      description: `${subscription ? `Your ${subscription.plan.name} plan` : 'Your plan'} is active. You don't need to pay again.`,
      tone: 'success',
    })
    navigate(`/app/w/${workspaceId}/billing`)
  }

  async function pay(session: CheckoutSession, terms: CheckoutTerms | null) {
    const previous = queryClient.getQueryData<Subscription>(subscriptionKey(workspaceId))
    const sessionProvider: BillingProvider = session.provider === 'cashfree' ? 'cashfree' : 'razorpay'
    setProvider(sessionProvider)
    setPayError(null)
    setStage('paying')
    try {
      let body: Schemas['CheckoutVerifyRequest']
      if (sessionProvider === 'cashfree') {
        const outcome = await openCashfreeCheckout(session)
        // The browser is leaving for the return URL; the billing page verifies when it comes back.
        if (outcome === 'redirecting') return
        body = { order_id: session.order_id ?? '' }
      } else {
        body = await openRazorpayCheckout(session)
      }
      setStage('verifying')
      const subscription = await unwrap(api.POST('/api/v1/billing/subscription/verify/', { body }))
      feedback.applied(subscription, previous, terms)
      reset()
      navigate(`/app/w/${workspaceId}/billing`)
    } catch (error) {
      if (terms) {
        // Keep the terms open with the reason, so the owner can try another payment method.
        setPayError(paymentErrorMessage(error))
        setStage('review')
        return
      }
      if (error instanceof CheckoutDismissed) {
        toast({ title: 'Payment not completed', description: 'The Razorpay window was closed before paying.', tone: 'info' })
      } else if (!feedback.failed(error)) {
        toast({ title: "Payment didn't go through", description: actionErrorMessage(error), tone: 'error' })
      }
      reset()
    }
  }

  async function checkout(plan: Plan, interval: BillingInterval) {
    setStage('creating')
    setPlanId(plan.id)
    setPayError(null)
    const previous = queryClient.getQueryData<Subscription>(subscriptionKey(workspaceId))
    setProvider(previous?.checkout_provider ?? 'razorpay')
    let session: CheckoutSession
    try {
      session = await unwrap(api.POST('/api/v1/billing/subscription/checkout/', { body: { plan_id: plan.id, interval } }))
    } catch (error) {
      if (isApiError(error, 'billing_profile_required')) {
        toast({
          title: 'Add your billing details first',
          description: `Invoices need your legal name, address and GSTIN if you have one.${
            previous?.checkout_provider === 'cashfree' ? ' Cashfree also needs a phone number.' : ''
          }`,
          tone: 'info',
        })
        const params = new URLSearchParams({ next: 'plans', plan: plan.id, interval })
        navigate(`/app/w/${workspaceId}/billing/profile?${params}`)
      } else if (isApiError(error, 'already_paid')) {
        await showPaidPlan()
      } else {
        toast({ title: "Couldn't start the checkout", description: actionErrorMessage(error), tone: 'error' })
      }
      reset()
      return
    }
    if (session.provider === 'razorpay' && session.terms) {
      setReview({ session, plan, interval, terms: session.terms })
      setStage('review')
      return
    }
    await pay(session, null)
  }

  /** The owner accepted the terms: open Razorpay Checkout. */
  async function confirm() {
    if (review) await pay(review.session, review.terms)
  }

  return { checkout, confirm, cancel: reset, stage, planId, provider, review, payError }
}

/** Verifies a Cashfree order after the browser comes back from Cashfree's return URL. */
export function useVerifyCashfreeOrder() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const feedback = useVerifyFeedback()
  const [verifying, setVerifying] = useState(false)

  async function verify(orderId: string) {
    setVerifying(true)
    const previous = queryClient.getQueryData<Subscription>(subscriptionKey(workspaceId))
    try {
      const subscription = await unwrap(api.POST('/api/v1/billing/subscription/verify/', { body: { order_id: orderId } }))
      feedback.applied(subscription, previous)
    } catch (error) {
      if (!feedback.failed(error)) {
        toast({ title: "We couldn't confirm this payment", description: actionErrorMessage(error), tone: 'error' })
      }
    } finally {
      setVerifying(false)
    }
  }

  return { verify, verifying }
}
