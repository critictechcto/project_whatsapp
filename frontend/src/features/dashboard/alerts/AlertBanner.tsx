import { X } from 'lucide-react'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { AlertIcon } from './AlertIcon'
import { AlertActionLink } from './AlertsProvider'
import { hideBannerAlerts, useAlertsPanel, useBannerAlerts } from './alertsContext'
import { useWorkspaceAlerts } from './api'
import { describeAlert } from './copy'

/**
 * The one banner at the top of every dashboard page: the most urgent alert (or a setup step that
 * needs attention) and "and N more", which opens the list. It can be hidden for this browser
 * session only; the nav marks stay, and a new alert shows it again.
 */
export function AlertBanner() {
  const { workspaceId, can } = useWorkspace()
  const panel = useAlertsPanel()
  const { shown, all } = useBannerAlerts()
  const accountCount = useWorkspaceAlerts().data?.whatsapp_account_count ?? 0
  const top = shown[0]
  if (!top) return null
  const copy = describeAlert(top, { accountCount, can })
  const more = all.length - 1
  const setup = top.setup && top.level !== 'urgent'

  return (
    <div
      role="region"
      aria-label="Workspace alert"
      data-alert-level={top.level}
      className={cn('border-b', setup ? 'border-accent/20 bg-accent-soft/60' : 'border-signal/20 bg-signal-soft/70')}
    >
      <div className="flex items-start gap-2.5 px-4 py-2.5 sm:items-center sm:px-8">
        <AlertIcon level={top.level} className="mt-0.5 sm:mt-0" />
        <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
          <p className="min-w-0 flex-1 text-[13px] text-ink">
            <strong className="font-medium">{copy.title}</strong>
            {` — ${copy.body}`}
            {copy.askAdmin ? ` ${copy.askAdmin}` : ''}
          </p>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            {copy.action && <AlertActionLink action={copy.action} />}
            {more > 0 && panel && (
              <button
                type="button"
                onClick={panel.open}
                className="touch-target text-[13px] font-medium text-ink underline underline-offset-2 hover:text-ink-2"
              >
                {`and ${more} more`}
                <span className="sr-only"> alert{more === 1 ? '' : 's'}: show all</span>
              </button>
            )}
          </div>
        </div>
        <button
          type="button"
          onClick={() => hideBannerAlerts(workspaceId, shown.map((alert) => alert.key))}
          aria-label="Hide for this session"
          className="touch-target grid size-8 shrink-0 place-items-center rounded-md text-muted hover:bg-ink/5 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/25"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}
