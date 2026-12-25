import { CircleHelp } from 'lucide-react'
import type { ReactNode } from 'react'
import { helpUrl } from '../../../config/site'
import { cn } from '../../../lib/cn'

type HelpLinkProps = {
  /** A help guide's slug; omit for the help centre home. */
  slug?: string
  hash?: string
  className?: string
  children: ReactNode
}

/**
 * A link from the dashboard to a help guide on the public site. The dashboard runs on
 * app.upchatz.com, which hosts no public pages, so it opens `https://upchatz.com/help/…` in a new tab.
 */
export function HelpLink({ slug, hash, className, children }: HelpLinkProps) {
  return (
    <a
      href={helpUrl(slug, hash)}
      target="_blank"
      rel="noopener noreferrer"
      className={cn('inline-flex items-center gap-1 text-[13px] font-medium text-accent-2 underline-offset-2 hover:underline', className)}
    >
      <CircleHelp className="size-3.5 shrink-0" aria-hidden="true" />
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  )
}
