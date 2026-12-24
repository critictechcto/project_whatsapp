import { Lock } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { Button, buttonClasses } from '../../../components/app'
import { useWorkspace } from '../../../lib/workspace'
import { Notice } from '../settings/ui/Notice'
import { useSubscription } from './queries'
import { TrialCheckoutContext, trialHeadline, useSendGate, useTrialCheckoutDialog } from './sendGate'
import { isAwaitingPayment, trialUnavailableText } from './trial'
import { TrialCheckoutDialog } from './TrialCheckoutDialog'

/**
 * Hosts the trial checkout dialog for the whole shell, so it outlives the banner or notice that
 * opened it (they disappear once the trial is paid, while the dialog shows its success state).
 */
export function TrialCheckoutProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const { data: subscription } = useSubscription()
  const value = useMemo(() => ({ open: () => setOpen(true) }), [])
  return (
    <TrialCheckoutContext value={value}>
      {children}
      {open && subscription && <TrialCheckoutDialog subscription={subscription} onClose={() => setOpen(false)} />}
    </TrialCheckoutContext>
  )
}

/** "Start trial" for the owner: opens the trial checkout; a plan link when the trial can't be bought. */
export function StartTrialButton({
  size = 'md',
  variant = 'primary',
  className,
  children,
}: {
  size?: 'sm' | 'md'
  variant?: 'primary' | 'secondary'
  className?: string
  children?: ReactNode
}) {
  const { workspaceId } = useWorkspace()
  const { data: subscription } = useSubscription()
  const shell = useTrialCheckoutDialog()
  const [localOpen, setLocalOpen] = useState(false)
  if (!subscription) return null
  if (!subscription.trial_offer?.can_buy_trial && !localOpen) {
    return (
      <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses(variant, size, className)}>
        Choose a plan
      </Link>
    )
  }
  return (
    <>
      <Button size={size} variant={variant} className={className} onClick={() => (shell ? shell.open() : setLocalOpen(true))}>
        {children ?? 'Start trial'}
      </Button>
      {localOpen && <TrialCheckoutDialog subscription={subscription} onClose={() => setLocalOpen(false)} />}
    </>
  )
}

/**
 * The plan has ended (`plan_ended`): nothing can be sent until a plan is active again. Owners and
 * admins get "Choose a plan"; other members are told to ask the owner.
 */
export function PlanEndedNotice({ children, className }: { children?: ReactNode; className?: string }) {
  const { workspaceId, can } = useWorkspace()
  const canChoose = can('admin')
  return (
    <Notice
      tone="warning"
      icon={<Lock className="size-4 text-amber" aria-hidden="true" />}
      title="Your plan has ended"
      className={className}
      action={
        canChoose ? (
          <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('primary', 'sm')}>
            Choose a plan
          </Link>
        ) : undefined
      }
    >
      {children ?? "Replies can't be sent until a plan is active. Your chats, contacts and history stay here."}{' '}
      {canChoose ? '' : 'Ask your workspace owner to choose a plan.'}
    </Notice>
  )
}

/** Inline reason for a disabled send action, with the owner's way out. */
export function SendBlockedNotice({
  children,
  planEnded,
  className,
}: {
  children?: ReactNode
  /** The text when the plan has ended (`plan_ended`); `children` is for the trial. */
  planEnded?: ReactNode
  className?: string
}) {
  const { can } = useWorkspace()
  const { blocked, reason, subscription } = useSendGate()
  if (!blocked) return null
  if (reason === 'plan_ended') return <PlanEndedNotice className={className}>{planEnded}</PlanEndedNotice>
  const isOwner = can('owner')
  const unavailable = trialUnavailableText(subscription?.trial_offer)
  return (
    <Notice
      tone="warning"
      icon={<Lock className="size-4 text-amber" aria-hidden="true" />}
      title="Start your trial to send messages"
      className={className}
      action={isOwner ? <StartTrialButton size="sm" /> : undefined}
    >
      {children ?? 'Nothing is sent from this workspace until the trial or a plan is paid.'}{' '}
      {isOwner ? (unavailable ?? '') : 'Ask the workspace owner to start the trial.'}
    </Notice>
  )
}

/** Shown on every dashboard page while the workspace awaits its first payment. */
export function TrialBanner() {
  const { can } = useWorkspace()
  const { data: subscription } = useSubscription()
  if (!subscription || !isAwaitingPayment(subscription)) return null
  const isOwner = can('owner')
  const canBuy = Boolean(subscription.trial_offer?.can_buy_trial)
  return (
    <div role="region" aria-label="Trial" className="border-b border-accent/20 bg-accent-soft/60">
      <div className="flex flex-col gap-2 px-4 py-2.5 sm:flex-row sm:items-center sm:gap-4 sm:px-8">
        <p className="min-w-0 flex-1 text-[13px] text-ink">
          <strong className="font-medium">{canBuy ? trialHeadline(subscription) : 'Choose a plan to start'}</strong>
          {' — '}
          {isOwner
            ? 'until then you can look around and connect your WhatsApp number, but nothing can be sent.'
            : 'nothing can be sent until then. Ask the workspace owner to start the trial.'}
        </p>
        {isOwner && <StartTrialButton size="sm" className="self-start sm:self-auto" />}
      </div>
    </div>
  )
}
