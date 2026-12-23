import { CircleCheck } from 'lucide-react'
import { Link } from 'react-router'
import { Button, buttonClasses, Dialog, Spinner } from '../../../components/app'
import { site } from '../../../config/site'
import { formatDate } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { FormError } from '../auth/FormError'
import { formatPaise, formatPlanPrice, gstSuffix } from './money'
import { featureLabels, limitLabel, type Subscription } from './plans'
import { usePublicPlans } from './queries'
import { addDays, offerSubtotal, trialUnavailableText } from './trial'
import { useTrialCheckout } from './useTrialCheckout'

const limitKeys = ['whatsapp_numbers', 'members', 'contacts'] as const

/**
 * Buys the paid trial. Before paying: the amount today, what the trial includes, its end date if
 * bought now, that nothing is charged after it, and the first-month offer with the API's numbers.
 * Razorpay Checkout (order mode) opens on top; this dialog steps aside while it is open.
 */
export function TrialCheckoutDialog({ subscription, onClose }: { subscription: Subscription; onClose: () => void }) {
  const { workspaceId, timeZone } = useWorkspace()
  const checkout = useTrialCheckout({ onLeave: onClose })
  const publicPlans = usePublicPlans()
  const busy = checkout.stage === 'creating' || checkout.stage === 'paying' || checkout.stage === 'verifying'
  const close = () => {
    if (busy) return
    checkout.reset()
    onClose()
  }

  // Razorpay Checkout is its own modal; keep this one out of its way (and out of its focus).
  if (checkout.stage === 'paying') return null

  if (checkout.stage === 'done' && checkout.subscription) {
    const started = checkout.subscription
    const offer = started.trial_offer.offer
    return (
      <Dialog
        open
        onOpenChange={(open) => !open && close()}
        size="md"
        title="Your trial has started"
        footer={
          <>
            <Link to={`/app/w/${workspaceId}/billing/plans`} onClick={close} className={buttonClasses('secondary', 'md')}>
              See plans
            </Link>
            <Button onClick={close}>Done</Button>
          </>
        }
      >
        <div className="flex flex-col gap-3 text-sm text-ink-2">
          <p className="flex items-start gap-2 text-ink">
            <CircleCheck className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden="true" />
            <span>
              You can now send messages, run campaigns and open your store. Your {started.plan.name} trial runs until{' '}
              {formatDate(started.trial_ends_at, timeZone)}.
            </span>
          </p>
          <p>Nothing is charged automatically when the trial ends.</p>
          {offer && (
            <p>
              Choose a monthly plan by {formatDate(offer.ends_at, timeZone)} to pay {offer.discount_percent}% less for your first month.
            </p>
          )}
        </div>
      </Dialog>
    )
  }

  const trial = subscription.trial_offer?.trial ?? null
  const unavailable = trialUnavailableText(subscription.trial_offer)
  const plan = subscription.plan
  const publicTrial = publicPlans.data?.trial ?? null
  const gstRate = subscription.gst_rate_percent
  const endsIfToday = trial ? formatDate(addDays(trial.days), timeZone) : null
  const monthly = plan.monthly_price_paise

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && close()}
      dismissible={!busy}
      size="md"
      title={trial ? `Start your ${trial.days}-day trial` : 'Start your trial'}
      description={`Try the ${plan.name} plan with your own WhatsApp number.`}
      footer={
        <>
          <Button variant="secondary" disabled={busy} onClick={close}>
            Not now
          </Button>
          {trial && (
            <Button loading={busy} onClick={() => void checkout.start()}>
              Pay {formatPaise(trial.amount_paise)}
            </Button>
          )}
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <FormError message={checkout.error ?? unavailable ?? undefined} />
        {checkout.stage === 'verifying' && (
          <p role="status" className="flex items-center gap-2 text-sm text-ink">
            <Spinner size="sm" label={null} /> Confirming your payment…
          </p>
        )}
        {trial ? (
          <dl aria-label="Trial terms" className="grid gap-3 rounded-lg border border-line bg-paper px-4 py-3 text-sm">
            <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
              <dt className="text-muted">Today</dt>
              <dd className="text-right font-medium text-ink">
                {formatPaise(trial.amount_paise)}
                {gstRate > 0 && (
                  <span className="font-normal text-muted">
                    {' '}
                    ({formatPlanPrice(trial.price_paise)}
                    {gstSuffix(gstRate)})
                  </span>
                )}
                , paid once
              </dd>
            </div>
            <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
              <dt className="text-muted">Trial ends</dt>
              <dd className="text-right text-ink">{endsIfToday}, if you start today</dd>
            </div>
            <div className="flex flex-wrap justify-between gap-x-4 gap-y-0.5">
              <dt className="text-muted">After the trial</dt>
              <dd className="text-right text-ink">No automatic charge after the trial</dd>
            </div>
          </dl>
        ) : (
          !unavailable && <p className="text-sm text-muted">The trial price isn&apos;t available right now. Please try again later.</p>
        )}

        <div className="text-[13px] text-ink-2">
          <p className="font-medium text-ink">What it includes</p>
          <p className="mt-0.5">
            The {plan.name} plan: {[...limitKeys.map((key) => limitLabel(key, plan.limits[key])), ...featureLabels(plan.features)].join(', ')}.
          </p>
        </div>

        {publicTrial && (
          <div className="text-[13px] text-ink-2">
            <p className="font-medium text-ink">First-month offer</p>
            <p className="mt-0.5">
              {trial
                ? `Choose any monthly plan by ${formatDate(addDays(trial.days + publicTrial.offer_days_after_trial), timeZone)}, during the trial or after it,`
                : 'Choose any monthly plan during the trial or soon after it'}{' '}
              and pay {publicTrial.first_month_discount_percent}% less for your first month
              {monthly
                ? ` (${plan.name}: ${formatPlanPrice(offerSubtotal(monthly, publicTrial.first_month_discount_percent))} instead of ${formatPlanPrice(monthly)}${gstSuffix(gstRate)})`
                : ''}
              . From the second month, the plan&apos;s normal price is charged by auto-pay until you cancel.
            </p>
          </div>
        )}

        <p className="text-[12.5px] text-muted">
          Payments are processed by Razorpay. Under Meta&apos;s current pricing, WhatsApp message charges are billed by Meta to your own
          WhatsApp Business Account, not by {site.name}.
        </p>
      </div>
    </Dialog>
  )
}
