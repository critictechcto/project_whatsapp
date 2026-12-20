import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { errorMessage } from '../../../api/errors'
import { Button } from '../../../components/app/Button'
import { Dialog } from '../../../components/app/Dialog'
import { site } from '../../../config/site'
import { Notice } from '../settings/ui/Notice'
import { useEmailVerification } from './emailVerification'
import { refreshMe, useMe } from './session'
import { useResendVerification } from './useResendVerification'

type EmailVerificationNoticeProps = {
  /** Completes "Confirm your email to …". */
  action: string
  /** An extra sentence, e.g. that a draft is saved. */
  children?: ReactNode
  /** Receives the focusable wrapper, e.g. for a dialog's `initialFocus`. */
  ref?: RefObject<HTMLDivElement | null>
  className?: string
}

/**
 * Says why an action is blocked until the email is confirmed, and offers to resend the email. Renders
 * nothing when the user isn't blocked. Once they confirm (in another tab, or on a phone), it turns
 * into a short "you can continue" line.
 */
export function EmailVerificationNotice({ action, children, ref, className }: EmailVerificationNoticeProps) {
  const ownRef = useRef<HTMLDivElement>(null)
  const wrapperRef = ref ?? ownRef
  const { blocked } = useEmailVerification()
  const verified = Boolean(useMe().data?.email_verified_at)
  const [startedBlocked] = useState(blocked)
  const [wasBlocked, setWasBlocked] = useState(blocked)
  if (blocked && !wasBlocked) setWasBlocked(true)
  const titleId = useId()
  const textId = useId()

  // Appearing disables the button that was pressed, and recovering removes the notice's own buttons:
  // catch the focus when that drops it.
  const previous = useRef(blocked)
  useLayoutEffect(() => {
    if (previous.current === blocked) return
    previous.current = blocked
    const active = document.activeElement
    if (!active || active === document.body || active.matches(':disabled')) wrapperRef.current?.focus()
  }, [blocked, wrapperRef])

  if (!wasBlocked) return null
  return (
    <div ref={wrapperRef} tabIndex={-1} role="group" aria-labelledby={titleId} aria-describedby={blocked ? textId : undefined} className={className} style={{ outline: 'none' }}>
      {blocked ? (
        <Notice
          tone="warning"
          role={startedBlocked ? undefined : 'alert'}
          title={<span id={titleId}>Confirm your email to {action}</span>}
        >
          <BlockedText textId={textId}>{children}</BlockedText>
        </Notice>
      ) : (
        <p id={titleId} role="status" className="text-sm text-ink">
          {verified ? 'Your email is confirmed. You can continue.' : 'You can continue now.'}
        </p>
      )}
    </div>
  )
}

function BlockedText({ textId, children }: { textId: string; children?: ReactNode }) {
  const queryClient = useQueryClient()
  const email = useMe().data?.email
  const resend = useResendVerification()
  const check = useMutation({ mutationFn: () => refreshMe(queryClient) })

  return (
    <>
      <p id={textId}>
        Open the link in the email for <span className="break-all font-medium text-ink">{email}</span>. Can't find it? Check your spam
        folder, or resend it. If it still doesn't come, write to{' '}
        <a href={`mailto:${site.email.support}`} className="touch-target font-medium text-accent-2 underline underline-offset-2">
          {site.email.support}
        </a>
        .{children && <> {children}</>}
      </p>
      <div className="mt-3 flex flex-wrap gap-3">
        <Button variant="secondary" size="sm" loading={resend.sending} disabled={resend.disabled} onClick={resend.resend}>
          Resend email
        </Button>
        <Button variant="secondary" size="sm" loading={check.isPending} onClick={() => check.mutate()}>
          I've confirmed it
        </Button>
      </div>
      {resend.coolingDown && <p className="mt-2">You can resend it again in a minute.</p>}
      <div role="status">
        {check.isSuccess && <p className="mt-2 text-ink">Not confirmed yet. Open the link in the email, then try again.</p>}
        {check.isError && <p className="mt-2 text-signal">{errorMessage(check.error)}</p>}
      </div>
    </>
  )
}

/** The same explanation as a dialog, for actions that start from a menu and have no dialog of their own. */
export function EmailVerificationDialog({ action, open, onClose }: { action: string; open: boolean; onClose: () => void }) {
  const noticeRef = useRef<HTMLDivElement>(null)
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Confirm your email first"
      initialFocus={noticeRef}
      footer={
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      <EmailVerificationNotice ref={noticeRef} action={action} />
    </Dialog>
  )
}
