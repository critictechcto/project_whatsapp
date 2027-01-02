import { Button } from '../../../components/app/Button'
import { useMe } from '../auth/session'
import { useResendVerification } from '../auth/useResendVerification'

/**
 * The "Confirm your email" reminder is one of the workspace alerts (`email_not_verified`, shown by
 * `alerts/AlertBanner`). When the API sets `email_verification_required`, connecting a number,
 * launching or resuming a campaign and inviting teammates are blocked meanwhile; each of those
 * explains it with `auth/EmailVerificationNotice`, also after the reminder was dismissed.
 */

/** sessionStorage key: the user id whose reminder was dismissed in this tab session. */
export const VERIFY_BANNER_DISMISSED_KEY = 'upchatz.verifyBannerDismissed'
// Reading and writing it: ./emailReminder.ts.

/** The reminder's words and "Resend email", inside the alert banner. */
export function EmailReminder() {
  const me = useMe()
  const resend = useResendVerification()
  return (
    <div role="status" className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
      <p className="min-w-0 flex-1 text-[13px] text-ink">
        <strong className="font-medium">Confirm your email</strong> — we sent a link to{' '}
        <span className="break-all font-medium">{me.data?.email ?? ''}</span>.
      </p>
      <Button
        variant="secondary"
        size="sm"
        className="self-start sm:self-auto"
        loading={resend.sending}
        disabled={resend.disabled}
        onClick={resend.resend}
      >
        Resend email
      </Button>
    </div>
  )
}
