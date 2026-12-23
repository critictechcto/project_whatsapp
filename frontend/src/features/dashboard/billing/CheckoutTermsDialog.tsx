import { Button, Dialog } from '../../../components/app'
import { formatDate } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { FormError } from '../auth/FormError'
import { formatPaise } from './money'
import type { CheckoutReview } from './useCheckout'
import { upiNote } from './trial'

type Props = {
  review: CheckoutReview
  error: string | null
  gstRate: number
  onConfirm: () => void
  onClose: () => void
}

/**
 * What a plan checkout charges, from `CheckoutSession.terms`, shown before Razorpay Checkout opens.
 * Razorpay's own page can read like a full charge for "this month", so this states the amount paid
 * today and the next charge (date and amount) in our words. It closes while Razorpay Checkout is open
 * (its own modal) and comes back with the reason when the payment doesn't go through.
 */
export function CheckoutTermsDialog({ review, error, gstRate, onConfirm, onClose }: Props) {
  const { timeZone } = useWorkspace()
  const { plan, terms } = review
  const nextDate = formatDate(terms.next_charge_at, timeZone)
  const every = terms.interval === 'annual' ? 'year' : 'month'
  const startsLater = terms.amount_today_paise === 0
  const offer = terms.discount_percent !== null && !startsLater

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Confirm your ${plan.name} plan`}
      description={startsLater ? `Your new plan starts on ${nextDate}.` : 'Check what you pay today and next, then approve auto-pay with Razorpay.'}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Not now
          </Button>
          <Button onClick={onConfirm}>
            {startsLater ? 'Approve auto-pay' : `Pay ${formatPaise(terms.amount_today_paise)} and approve auto-pay`}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <FormError message={error ?? undefined} />
        <dl aria-label="Payment terms" className="grid gap-3 rounded-lg border border-line bg-paper px-4 py-3 text-sm">
          <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
            <dt className="text-muted">Today</dt>
            <dd className="text-right font-medium text-ink">
              {startsLater
                ? 'Nothing today'
                : offer
                  ? `${formatPaise(terms.amount_today_paise)} for your first month (${terms.discount_percent}% off)`
                  : `${formatPaise(terms.amount_today_paise)} for your first ${every}`}
            </dd>
          </div>
          <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
            <dt className="text-muted">{startsLater ? 'First charge' : 'Next charge'}</dt>
            <dd className="text-right font-medium text-ink">
              {formatPaise(terms.next_charge_paise)} on {nextDate}
            </dd>
          </div>
          <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
            <dt className="text-muted">After that</dt>
            <dd className="text-right text-ink">
              {formatPaise(terms.next_charge_paise)} every {every} by auto-pay
            </dd>
          </div>
        </dl>
        <ul className="flex list-disc flex-col gap-1.5 pl-5 text-[13px] text-ink-2">
          {gstRate > 0 && <li>Amounts include {gstRate}% GST.</li>}
          {terms.note && <li>{terms.note}</li>}
          <li>{upiNote(terms.next_charge_paise)}</li>
          <li>{terms.cancel_hint}</li>
        </ul>
      </div>
    </Dialog>
  )
}
