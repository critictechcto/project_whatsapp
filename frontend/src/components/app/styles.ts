import { cn } from '../../lib/cn'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'link'
export type ButtonSize = 'sm' | 'md' | 'lg' | 'icon' | 'icon-sm'

/*
 * Touch targets: on a coarse pointer (phones, tablets) every control of the kit offers at least a
 * 44 px target, while mouse layouts keep their size. Buttons and other small controls carry
 * `touch-target` (app.css), an invisible 44 px hit area that leaves the look unchanged. Elements that
 * can't host one (inputs, rows that already use `::after`) grow with `pointer-coarse:` instead.
 */

const buttonVariants: Record<ButtonVariant, string> = {
  primary: 'bg-ink text-paper hover:bg-ink-2 disabled:bg-ink/40',
  secondary: 'border border-line bg-card text-ink hover:border-ink/40 disabled:text-muted',
  ghost: 'text-ink hover:bg-ink/5 disabled:text-muted',
  danger: 'bg-signal text-white hover:bg-[#8a3a19] disabled:bg-signal/40',
  // Link buttons take no size classes, so their touch hit area comes with the variant.
  link: 'touch-target text-accent-2 underline-offset-4 hover:underline disabled:text-muted',
}

const buttonSizes: Record<ButtonSize, string> = {
  sm: 'touch-target h-8 gap-1.5 px-3 text-[13px]',
  md: 'touch-target h-10 gap-2 px-4 text-sm',
  lg: 'h-11 gap-2 px-5 text-[15px]',
  icon: 'touch-target size-10',
  'icon-sm': 'touch-target size-8',
}

/** Button classes, also for router `<Link>`s that should look like buttons. */
export function buttonClasses(variant: ButtonVariant = 'primary', size: ButtonSize = 'md', className?: string) {
  return cn(
    'inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded-md font-medium transition-colors disabled:cursor-not-allowed',
    variant !== 'link' && buttonSizes[size],
    buttonVariants[variant],
    className,
  )
}

/**
 * Shared look of text inputs, textareas and selects. An input can't host a pseudo-element hit area,
 * so on a coarse pointer it grows to 44 px (`min-height` wins over a smaller `h-*` from a caller).
 */
export const controlClasses = cn(
  'w-full rounded-md border border-line bg-card px-3 text-sm text-ink placeholder:text-muted/80 pointer-coarse:min-h-11',
  'transition-colors hover:border-ink/30 focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/25',
  'disabled:cursor-not-allowed disabled:bg-paper-2 disabled:text-muted',
  'aria-[invalid=true]:border-signal aria-[invalid=true]:focus-visible:ring-signal/25',
)

/**
 * One tab of a tab bar, shared by `Tabs` and the section navs (automations, store). The underline is
 * an `::after`, so on a coarse pointer the tab grows to 44 px instead of taking a `touch-target`.
 */
export function tabClasses(selected: boolean) {
  return cn(
    'relative inline-flex h-10 shrink-0 items-center gap-2 px-3 text-sm font-medium transition-colors pointer-coarse:h-11',
    'after:absolute after:inset-x-2 after:-bottom-px after:h-0.5',
    selected ? 'text-ink after:bg-ink' : 'text-muted after:bg-transparent hover:text-ink',
  )
}

/**
 * A `<label>` wrapped around a bare checkbox or radio (one named by `aria-label`, without a visible
 * label row): on a coarse pointer it gives the 16 px box a 44 px hit area.
 */
export const choiceHitAreaClasses = 'touch-target inline-flex shrink-0 align-middle'

/** Floating surfaces: menus, popovers, listboxes. */
export const popoverClasses =
  'z-50 rounded-lg border border-line bg-card shadow-[0_1px_0_rgba(16,39,31,0.04),0_18px_40px_-18px_rgba(16,39,31,0.35)]'
