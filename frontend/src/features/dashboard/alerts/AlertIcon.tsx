import { CircleAlert, Info, TriangleAlert } from 'lucide-react'
import { cn } from '../../../lib/cn'
import type { AlertLevel } from './api'

/**
 * The level as a shape and a colour, never colour alone: a triangle for urgent, a circle with "!"
 * for attention, an "i" for info. Decorative: the text next to it, or a description, says it.
 */
export function AlertIcon({ level, className }: { level: AlertLevel; className?: string }) {
  const Icon = level === 'urgent' ? TriangleAlert : level === 'attention' ? CircleAlert : Info
  return (
    <Icon
      aria-hidden="true"
      data-alert-level={level}
      className={cn(
        'size-4 shrink-0',
        level === 'urgent' ? 'text-signal' : level === 'attention' ? 'text-amber' : 'text-accent-2',
        className,
      )}
    />
  )
}
