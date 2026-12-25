import { useEffect, useRef } from 'react'
import { Link, useSearchParams } from 'react-router'
import { buttonClasses, PageHeader, Spinner } from '../../../components/app'
import { useWorkspace } from '../../../lib/workspace'
import { HelpLink } from '../help/HelpLink'
import { BillingProfileSummary } from './BillingProfileSummary'
import { InvoicesCard } from './InvoicesCard'
import { useSubscription } from './queries'
import { useTrialCheckoutDialog } from './sendGate'
import { SubscriptionCard } from './SubscriptionCard'
import { UsageCard } from './UsageCard'
import { useVerifyCashfreeOrder } from './useCheckout'

export function BillingPage() {
  const { workspaceId, can } = useWorkspace()

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="Billing"
        description="Your plan, usage, billing details and invoices."
        actions={
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <HelpLink slug="upchatz-trial-and-plans">How the trial and plans work</HelpLink>
            {can('owner') && (
              <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('secondary', 'md')}>
                See plans
              </Link>
            )}
          </div>
        }
      />
      <CashfreeReturn />
      <TrialReturn />
      <SubscriptionCard />
      <div className="grid gap-6 lg:grid-cols-2">
        <UsageCard />
        <BillingProfileSummary />
      </div>
      <InvoicesCard />
    </div>
  )
}

/**
 * Redirect fallback: browsers that can't show Cashfree's modal come back to
 * `billing?cf_order_id=…`. Verify that order once, then drop the parameter.
 */
function CashfreeReturn() {
  const [params, setParams] = useSearchParams()
  const { can } = useWorkspace()
  const { verify, verifying } = useVerifyCashfreeOrder()
  const handled = useRef<string | null>(null)
  const orderId = params.get('cf_order_id')

  useEffect(() => {
    if (!orderId || handled.current === orderId) return
    handled.current = orderId
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        next.delete('cf_order_id')
        return next
      },
      { replace: true },
    )
    // Only the owner may verify; for anyone else the subscription refreshes on its own.
    if (can('owner')) void verify(orderId)
    // verify and can are stable enough for a one-off call keyed on the order id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId])

  if (!verifying) return null
  return (
    <div role="status" className="flex items-center gap-3 rounded-lg border border-line bg-card px-4 py-3 text-sm text-ink">
      <Spinner size="sm" label="Confirming payment" />
      Confirming your payment with Cashfree…
    </div>
  )
}

/** Back from the billing details form (`?start_trial=1`): reopen the trial checkout for the owner. */
function TrialReturn() {
  const [params, setParams] = useSearchParams()
  const { can } = useWorkspace()
  const subscription = useSubscription()
  const dialog = useTrialCheckoutDialog()
  const requested = params.get('start_trial') === '1'
  const ready = subscription.data !== undefined

  useEffect(() => {
    if (!requested || !ready) return
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        next.delete('start_trial')
        return next
      },
      { replace: true },
    )
    if (can('owner') && subscription.data?.trial_offer?.can_buy_trial) dialog?.open()
    // A one-off check keyed on the parameter, once the subscription is loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requested, ready])

  return null
}
