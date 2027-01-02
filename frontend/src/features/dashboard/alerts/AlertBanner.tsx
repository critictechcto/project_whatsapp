import { MailWarning, X } from 'lucide-react'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { useMe } from '../auth/session'
import { TrialReminder } from '../billing/TrialGate'
import { EmailReminder } from '../shell/EmailVerificationBanner'
import { dismissEmailReminder } from '../shell/emailReminder'
import { AlertIcon } from './AlertIcon'
import { AlertActionLink } from './AlertsProvider'
import { hideBannerAlerts, useAlertsPanel, useBannerAlerts } from './alertsContext'
import { useWorkspaceAlerts, type WorkspaceAlert } from './api'
import { describeAlert, unhideableKinds } from './copy'

/**
 * The one banner at the top of every dashboard page: the most urgent alert, or a setup step that
 * needs attention (start the trial, confirm your email), and "and N more", which opens the list.
 * It replaces the separate email and trial banners, so they never stack. It can be hidden for this
 * browser session only (not the trial or plan gate, which stop everything); the nav marks stay,
 * and a new alert shows it again.
 */
export function AlertBanner() {
  const { workspaceId, can, timeZone } = useWorkspace()
  const panel = useAlertsPanel()
  const me = useMe().data
  const { shown, all } = useBannerAlerts()
  const accountCount = useWorkspaceAlerts().data?.whatsapp_account_count ?? 0
  const top = shown[0]
  if (!top) return null
  const more = all.length - 1
  const setup = top.setup && top.level !== 'urgent'
  const hideable = !unhideableKinds.has(top.kind)

  const hide = () => {
    if (top.kind === 'email_not_verified' && me) dismissEmailReminder(me.id)
    // The trial and plan gates stay: only the other shown alerts are hidden.
    hideBannerAlerts(
      workspaceId,
      shown.filter((alert) => !unhideableKinds.has(alert.kind)).map((alert) => alert.key),
    )
  }

  return (
    <div
      role="region"
      // The trial keeps its own name (the trial checkout is started from here).
      aria-label={top.kind === 'trial_not_started' ? 'Trial' : 'Workspace alert'}
      data-alert-level={top.level}
      className={cn(
        'border-b',
        top.kind === 'email_not_verified'
          ? 'border-amber/20 bg-amber-soft'
          : setup
            ? 'border-accent/20 bg-accent-soft/60'
            : 'border-signal/20 bg-signal-soft/70',
      )}
    >
      <div className="flex items-start gap-2.5 px-4 py-2.5 sm:items-center sm:px-8">
        {top.kind === 'email_not_verified' ? (
          <MailWarning className="mt-0.5 size-4 shrink-0 text-amber sm:mt-0" aria-hidden="true" />
        ) : (
          <AlertIcon level={top.level} className="mt-0.5 sm:mt-0" />
        )}
        <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
          <BannerContent alert={top} context={{ accountCount, can, email: me?.email, timeZone }} />
          {more > 0 && panel && (
            <button
              type="button"
              onClick={panel.open}
              className="touch-target self-start text-[13px] font-medium text-ink underline underline-offset-2 hover:text-ink-2 sm:self-auto"
            >
              {`and ${more} more`}
              <span className="sr-only"> alert{more === 1 ? '' : 's'}: show all</span>
            </button>
          )}
        </div>
        {hideable && (
          <button
            type="button"
            onClick={hide}
            aria-label={top.kind === 'email_not_verified' ? 'Dismiss email reminder' : 'Hide for this session'}
            className="touch-target grid size-8 shrink-0 place-items-center rounded-md text-muted hover:bg-ink/5 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/25"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  )
}

function BannerContent({ alert, context }: { alert: WorkspaceAlert; context: Parameters<typeof describeAlert>[1] }) {
  if (alert.kind === 'trial_not_started') return <TrialReminder />
  if (alert.kind === 'email_not_verified') return <EmailReminder />
  const copy = describeAlert(alert, context)
  return (
    <>
      <p className="min-w-0 flex-1 text-[13px] text-ink">
        <strong className="font-medium">{copy.title}</strong>
        {` — ${copy.body}`}
        {copy.askAdmin ? ` ${copy.askAdmin}` : ''}
      </p>
      {copy.action && <AlertActionLink action={copy.action} className="self-start sm:self-auto" />}
    </>
  )
}
