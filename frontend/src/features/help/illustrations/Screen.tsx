import type { ReactNode } from 'react'
import { cn } from '../../../lib/cn'
import { useStepNumber } from '../components/context'

/*
 * Drawn screens for the guides, in HTML and CSS like features/landing/mockups/. They are pictures:
 * hidden from screen readers (the figure's caption says what they show) and never interactive. Text
 * in them stays at 12 px or more. No Meta or WhatsApp logos.
 */

/** A browser window with the page's address, around a drawn screen. */
export function Screen({ address, className, children }: { address: string; className?: string; children: ReactNode }) {
  return (
    <div aria-hidden="true" className={cn('overflow-hidden rounded-lg border border-line bg-card select-none', className)}>
      <div className="flex h-9 items-center gap-3 border-b border-line-2 bg-paper/80 px-3">
        <span className="flex shrink-0 gap-1.5">
          <span className="size-2.5 rounded-full bg-line" />
          <span className="size-2.5 rounded-full bg-line" />
          <span className="size-2.5 rounded-full bg-line" />
        </span>
        <span className="min-w-0 flex-1 truncate rounded bg-card px-2 py-0.5 font-mono text-[12px] text-muted">{address}</span>
      </div>
      {children}
    </div>
  )
}

/**
 * Marks the thing to press in a drawn screen: a ring in the signal colour with the number of the
 * step it belongs to, so the drawing points back at the instruction. Plain when `on` is false.
 */
export function Highlight({ on = true, className, children }: { on?: boolean; className?: string; children: ReactNode }) {
  const step = useStepNumber()
  if (!on) return <span className={cn('block', className)}>{children}</span>
  return (
    <span className={cn('relative block rounded-md ring-2 ring-signal ring-offset-[3px] ring-offset-card', className)}>
      {children}
      {step !== null && (
        <span className="absolute -right-3 -top-3 grid size-6 place-items-center rounded-full bg-signal font-display text-[12px] font-semibold text-paper">
          {step}
        </span>
      )}
    </span>
  )
}

/** A filled-in form field: its label, the value typed in, and an optional hint below. */
export function DrawnField({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <span className="block">
      <span className="block text-[12.5px] font-medium text-ink">
        {label}
        <span className="ml-0.5 text-signal">*</span>
      </span>
      <span className="mt-1 block truncate rounded-md border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink">{value}</span>
      {hint && <span className="mt-1 block text-[12px] text-muted">{hint}</span>}
    </span>
  )
}

/** A drawn button. `primary` is the dark button of the dashboard. */
export function DrawnButton({ children, variant = 'primary', className }: { children: ReactNode; variant?: 'primary' | 'secondary'; className?: string }) {
  return (
    <span
      className={cn(
        'flex items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-center text-[13px] font-medium',
        variant === 'primary' ? 'bg-ink text-paper' : 'border border-line bg-card text-ink',
        className,
      )}
    >
      {children}
    </span>
  )
}
