import { ExternalLink } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { Button, buttonClasses, Drawer } from '../../../components/app'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { useMe } from '../auth/session'
import { useResendVerification } from '../auth/useResendVerification'
import { StartTrialButton } from '../billing/TrialGate'
import { AlertIcon } from './AlertIcon'
import { AlertsPanelContext, useAlertList } from './alertsContext'
import { useAlertsRefresh, useWorkspaceAlerts, type WorkspaceAlert } from './api'
import { describeAlert, levelLabels, type AlertAction } from './copy'

/** Hosts the alerts list for the whole shell and keeps alerts fresh on realtime events. */
export function AlertsProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  useAlertsRefresh()
  const value = useMemo(() => ({ open: () => setOpen(true) }), [])
  return (
    <AlertsPanelContext value={value}>
      {children}
      <AlertsPanel open={open} onOpenChange={setOpen} />
    </AlertsPanelContext>
  )
}

function AlertsPanel({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const alerts = useAlertList()
  const query = useWorkspaceAlerts()
  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      side="right"
      width="max-w-md"
      title="Workspace alerts"
      description="Problems to fix, most urgent first. Each one clears by itself once it is fixed."
    >
      {alerts.length === 0 ? (
        <p className="text-sm text-muted">{query.isError ? "Couldn't load alerts. Try again in a moment." : 'Nothing needs your attention right now.'}</p>
      ) : (
        <ul className="flex flex-col gap-3" aria-label="Alerts">
          {alerts.map((alert) => (
            <AlertItem key={alert.key} alert={alert} onNavigate={() => onOpenChange(false)} />
          ))}
        </ul>
      )}
    </Drawer>
  )
}

function AlertItem({ alert, onNavigate }: { alert: WorkspaceAlert; onNavigate: () => void }) {
  const { can, timeZone, workspaceId } = useWorkspace()
  const accountCount = useWorkspaceAlerts().data?.whatsapp_account_count ?? 0
  const email = useMe().data?.email
  const copy = describeAlert(alert, { accountCount, can, email, timeZone })
  const special =
    alert.kind === 'trial_not_started' && can('owner') ? (
      <StartTrialButton size="sm" variant="secondary" />
    ) : alert.kind === 'email_not_verified' ? (
      <ResendEmailButton />
    ) : null
  return (
    <li
      className={cn(
        'rounded-lg border px-4 py-3',
        alert.level === 'urgent' ? 'border-signal/25 bg-signal-soft/50' : alert.level === 'attention' ? 'border-amber/25 bg-amber-soft/50' : 'border-line bg-paper',
      )}
    >
      <div className="flex items-start gap-2.5">
        <AlertIcon level={alert.level} className="mt-0.5" />
        <div className="min-w-0 flex-1">
          <p className="font-mono text-[12px] uppercase tracking-[0.12em] text-muted">{alert.setup ? 'Setup step' : levelLabels[alert.level]}</p>
          <p className="mt-0.5 text-sm font-medium text-ink">{copy.title}</p>
          <p className="mt-1 text-[13px] leading-5 text-ink-2">{copy.body}</p>
          {copy.askAdmin && <p className="mt-1 text-[13px] leading-5 text-muted">{copy.askAdmin}</p>}
          {alert.campaigns.length > 0 && (
            <ul className="mt-1.5 flex flex-col gap-1" aria-label="Campaigns it paused">
              {alert.campaigns.map((campaign) => (
                <li key={campaign.id}>
                  <Link
                    to={`/app/w/${workspaceId}/campaigns/${campaign.id}`}
                    onClick={onNavigate}
                    className="touch-target text-[13px] font-medium text-accent-2 underline underline-offset-2 hover:text-accent"
                  >
                    {campaign.name}
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {(special || copy.action || copy.adminAction) && (
            <div className="mt-2.5 flex flex-wrap gap-2">
              {special ?? (copy.action && <AlertActionLink action={copy.action} onNavigate={onNavigate} />)}
              {copy.adminAction && <AlertActionLink action={copy.adminAction} onNavigate={onNavigate} />}
            </div>
          )}
        </div>
      </div>
    </li>
  )
}

/** The alert's one action: a dashboard page, or a guide opened in a new tab. */
export function AlertActionLink({ action, onNavigate, className }: { action: AlertAction; onNavigate?: () => void; className?: string }) {
  const { workspaceId } = useWorkspace()
  if ('to' in action) {
    return (
      <Link to={`/app/w/${workspaceId}/${action.to}`} onClick={onNavigate} className={buttonClasses('secondary', 'sm', className)}>
        {action.label}
      </Link>
    )
  }
  return (
    <a href={action.href} target="_blank" rel="noopener noreferrer" className={buttonClasses('secondary', 'sm', className)}>
      {action.label}
      <ExternalLink className="size-3.5" aria-hidden="true" />
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  )
}

function ResendEmailButton() {
  const resend = useResendVerification()
  return (
    <Button variant="secondary" size="sm" loading={resend.sending} disabled={resend.disabled} onClick={resend.resend}>
      Resend email
    </Button>
  )
}
