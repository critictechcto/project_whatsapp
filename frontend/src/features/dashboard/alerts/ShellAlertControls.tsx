import { ChevronRight } from 'lucide-react'
import { cn } from '../../../lib/cn'
import { AlertIcon } from './AlertIcon'
import { useAlertList, useAlertsPanel } from './alertsContext'
import { higherLevel, markDescription, type NavMark } from './marks'

/**
 * "Workspace alerts" above the nav, shown while there are any: opens the list. The count sits in a
 * box with the level's icon, unlike the plain numbers elsewhere in the nav.
 */
export function AlertsButton({ onOpen }: { onOpen?: () => void }) {
  const alerts = useAlertList()
  const panel = useAlertsPanel()
  if (alerts.length === 0 || !panel) return null
  const level = alerts.reduce<NavMark['level'] | undefined>((top, alert) => higherLevel(top, alert.level), undefined)!
  return (
    <button
      type="button"
      onClick={() => {
        onOpen?.()
        panel.open()
      }}
      className={cn(
        'flex h-9 w-full items-center gap-2.5 rounded-md border px-2.5 text-left text-sm font-medium text-ink transition-colors pointer-coarse:h-11',
        level === 'urgent' ? 'border-signal/25 bg-signal-soft/60 hover:bg-signal-soft' : level === 'attention' ? 'border-amber/25 bg-amber-soft/60 hover:bg-amber-soft' : 'border-line bg-card hover:bg-ink/[0.04]',
      )}
    >
      <AlertIcon level={level} />
      <span className="min-w-0 flex-1 truncate">Workspace alerts</span>
      <span className="rounded border border-line bg-card px-1.5 font-mono text-[12px] tabular-nums text-ink-2">
        {alerts.length}
        <span className="sr-only">{`: ${markDescription({ level, count: alerts.length })}`}</span>
      </span>
      <ChevronRight className="size-4 shrink-0 text-muted" aria-hidden="true" />
    </button>
  )
}

/**
 * A nav mark: the level's icon on a small disc, inside the link or button it marks. Its words go in
 * a separate element named by `aria-describedby` (`NavMarkDescription`), so the control's
 * accessible name stays the page's name.
 */
export function NavMarkIcon({ mark, className }: { mark: NavMark; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-nav-mark={mark.level}
      className={cn('grid size-5 shrink-0 place-items-center rounded-full bg-card ring-1 ring-line-2', className)}
    >
      <AlertIcon level={mark.level} className="size-3.5" />
    </span>
  )
}

export function NavMarkDescription({ id, mark }: { id: string; mark: NavMark }) {
  return (
    <span id={id} className="sr-only">
      {markDescription(mark)}
    </span>
  )
}
