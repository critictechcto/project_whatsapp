import { CircleHelp } from 'lucide-react'
import { failureHelpAnchor, failureHelpSlug, isUpchatzCode } from '../../../components/app/whatsapp/failureCodes'
import { helpUrl } from '../../../config/site'
import { cn } from '../../../lib/cn'

type FailureHelpLinkProps = {
  /** The failure code of the message or recipient; unknown or empty codes go to "Another code". */
  code: string | null | undefined
  /** The reason as shown next to the link, for screen readers: "Not delivered: …". */
  reason: string
  className?: string
}

/**
 * "See why and what to do": opens the code's section of the failed-message guide on
 * https://upchatz.com in a new tab (the dashboard host has no public pages): on the page of its cause,
 * such as /help/failed-customer-number/#code-131026, or the overview's "Another code" for codes not
 * listed. A 44 px target on touch.
 */
export function FailureHelpLink({ code, reason, className }: FailureHelpLinkProps) {
  return (
    <a
      href={helpUrl(failureHelpSlug(code), failureHelpAnchor(code))}
      target="_blank"
      rel="noopener noreferrer"
      className={cn(
        'touch-target inline-flex items-center gap-1 text-[12px] font-medium text-accent-2 underline underline-offset-2 hover:text-accent pointer-coarse:text-[13px]',
        className,
      )}
    >
      <CircleHelp className="size-3.5 shrink-0" aria-hidden="true" />
      {/* The space stays outside the hidden span: accessible-name rules trim each element's own text. */}
      See why and what to do{' '}
      <span className="sr-only">
        about “{reason.replace(/\.$/, '')}”{code && !isUpchatzCode(code) ? ` (code ${code})` : ''}, opens in a new tab
      </span>
    </a>
  )
}
