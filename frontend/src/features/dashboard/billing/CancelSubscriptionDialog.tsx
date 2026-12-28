import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, unwrap } from '../../../api/client'
import { Button, Dialog, useToast } from '../../../components/app'
import { site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { formatDate } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { FormError } from '../auth/FormError'
import { actionErrorMessage } from '../settings/ui/hooks'
import { formatPaise } from './money'
import type { Subscription } from './plans'
import { billingKeys, subscriptionKey } from './queries'
import type { OfferMonth } from './trial'

/**
 * Cancels the plan. In the discounted first month Razorpay's mandate is cancelled at once (nothing
 * more is charged) and the plan stays until the paid month ends, so only that option is offered.
 */
export function CancelSubscriptionDialog({
  subscription,
  offerMonth = null,
  onClose,
}: {
  subscription: Subscription
  offerMonth?: OfferMonth | null
  onClose: () => void
}) {
  const { workspaceId, timeZone } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [atPeriodEnd, setAtPeriodEnd] = useState(true)
  const periodEnd = formatDate(subscription.current_period_end, timeZone)

  const cancel = useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/billing/subscription/cancel/', { body: { at_period_end: atPeriodEnd } })),
    onSuccess: (updated) => {
      queryClient.setQueryData(subscriptionKey(workspaceId), updated)
      void queryClient.invalidateQueries({ queryKey: billingKeys.all(workspaceId), predicate: (query) => query.queryKey[3] !== 'subscription' })
      toast({
        title: 'Subscription cancelled',
        description: updated.cancel_at_period_end ? `You keep access until ${formatDate(updated.current_period_end, timeZone)}.` : undefined,
        tone: 'success',
      })
      onClose()
    },
  })

  const endOfPeriod = {
    value: true,
    title: offerMonth ? 'At the end of your first month' : 'At the end of the billing period',
    description: offerMonth
      ? `Auto-pay stops now and nothing more is charged. Keep using ${subscription.plan.name} until ${periodEnd}.`
      : `Keep using ${subscription.plan.name} until ${periodEnd}. ${
          subscription.payment_mode === 'one_time' ? "We won't send renewal reminders." : "You won't be charged again."
        }`,
  }
  const options = offerMonth
    ? [endOfPeriod]
    : [
        endOfPeriod,
        {
          value: false,
          title: 'Immediately',
          description: `Paid features and replies to customers stop now. For questions about the unused period, email ${site.email.support}.`,
        },
      ]

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !cancel.isPending && onClose()}
      dismissible={!cancel.isPending}
      size="sm"
      title="Cancel subscription?"
      description="Your workspace, contacts and message history stay in place."
      footer={
        <>
          <Button variant="secondary" disabled={cancel.isPending} onClick={onClose}>
            Keep subscription
          </Button>
          <Button variant="danger" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            Cancel subscription
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3">
        <FormError message={cancel.isError ? actionErrorMessage(cancel.error) : undefined} />
        {offerMonth && (
          <p className="text-sm text-ink-2">
            You paid {formatPaise(offerMonth.paidPaise)} for your first month at {offerMonth.percent}% off. Cancel now and the full price
            is never charged.
          </p>
        )}
        {subscription.payment_mode === 'autopay' && (
          <p className="text-[13px] text-muted">To switch plans, cancel here and then choose the new plan: it starts on {periodEnd}.</p>
        )}
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-[13px] font-medium text-ink">When should it end?</legend>
          {options.map((option) => (
            <label
              key={String(option.value)}
              className={cn(
                'flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 pointer-coarse:min-h-11',
                atPeriodEnd === option.value ? 'border-accent bg-accent-soft/40' : 'border-line hover:border-ink/20',
              )}
            >
              <input
                type="radio"
                name="cancel-timing"
                checked={atPeriodEnd === option.value}
                onChange={() => setAtPeriodEnd(option.value)}
                className="mt-1 accent-[var(--color-accent)]"
              />
              <span>
                <span className="block text-sm font-medium text-ink">{option.title}</span>
                <span className="block text-[13px] text-muted">{option.description}</span>
              </span>
            </label>
          ))}
        </fieldset>
      </div>
    </Dialog>
  )
}
