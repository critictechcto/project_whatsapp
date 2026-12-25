import { Info, Lightbulb, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '../../../lib/cn'

export type CalloutTone = 'tip' | 'warning' | 'important'

const tones: Record<CalloutTone, { label: string; icon: LucideIcon; box: string; iconClass: string }> = {
  tip: { label: 'Tip', icon: Lightbulb, box: 'border-accent bg-accent-soft/40', iconClass: 'text-accent-2' },
  warning: { label: 'Warning', icon: TriangleAlert, box: 'border-signal bg-signal-soft/55', iconClass: 'text-signal' },
  important: { label: 'Important', icon: Info, box: 'border-amber bg-amber-soft/60', iconClass: 'text-amber' },
}

/**
 * A tip, warning or important note beside the steps. The kind is written out ("Warning: …"), so the
 * colour is never the only signal.
 */
export function Callout({ tone, title, children }: { tone: CalloutTone; title: string; children?: ReactNode }) {
  const { label, icon: Icon, box, iconClass } = tones[tone]
  return (
    <div role="note" className={cn('flex gap-3 rounded-r-md border-l-[3px] px-4 py-3.5', box)}>
      <Icon aria-hidden="true" className={cn('mt-[3px] size-[18px] shrink-0', iconClass)} />
      <div className="min-w-0 space-y-2 text-[16px] leading-[1.65] text-ink">
        <p className="font-semibold">
          {label}: {title}
        </p>
        {children}
      </div>
    </div>
  )
}
