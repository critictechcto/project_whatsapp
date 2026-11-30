import { ExternalLink, TriangleAlert } from 'lucide-react'
import { useWorkspace } from '../../../../lib/workspace'
import { useMetaSpend } from '../api'
import { currentMonth, WHATSAPP_MANAGER_URL } from '../metaSpend'

/**
 * Shown while Meta is refusing messages because of a payment issue on the business's own WhatsApp
 * Business Account (`payment_issue.failed_last_7_days > 0`, Meta error 131042). It has no dismiss
 * button: it goes away once messages stop failing for this reason.
 */
export function PaymentIssueBanner({ failedLast7Days }: { failedLast7Days: number }) {
  if (failedLast7Days <= 0) return null
  return (
    <div role="alert" className="flex items-start gap-3 rounded-xl border border-signal/30 bg-signal-soft/70 px-4 py-3 text-sm">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-signal" aria-hidden="true" />
      <div className="min-w-0">
        <p className="font-medium text-ink">
          Meta stopped delivering some messages because of a payment issue. Add or fix the payment method in WhatsApp Manager.
        </p>
        <p className="mt-0.5 text-ink-2">
          {failedLast7Days === 1 ? '1 message' : `${failedLast7Days.toLocaleString('en-IN')} messages`} failed for this reason in the last 7
          days.{' '}
          <a
            href={WHATSAPP_MANAGER_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 font-medium text-signal underline underline-offset-2"
          >
            Open WhatsApp Manager
            <ExternalLink className="size-3.5" aria-hidden="true" />
            <span className="sr-only">(opens in a new tab)</span>
          </a>
        </p>
      </div>
    </div>
  )
}

/** The banner for this month's report (shared query with the Meta charges card and tab). Renders nothing while loading or on error. */
export function MetaPaymentIssueBanner() {
  const { timeZone } = useWorkspace()
  const query = useMetaSpend(currentMonth(timeZone))
  return <PaymentIssueBanner failedLast7Days={query.data?.payment_issue.failed_last_7_days ?? 0} />
}
