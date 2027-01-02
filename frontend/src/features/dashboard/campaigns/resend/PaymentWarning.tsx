import { Notice } from '../components/Notice'
import { FailureHelpLink } from '../../help/FailureHelpLink'

/**
 * Meta still can't charge the WhatsApp Business Account (131042): every message sent now fails
 * again. Shown in the resend dialog and at the resend draft's review step.
 */
export function PaymentWarning({ className }: { className?: string }) {
  return (
    <Notice
      tone="error"
      className={className}
      title="Fix the payment method at Meta before you send"
      action={<FailureHelpLink code="131042" reason="There is a problem with your payment method at Meta" />}
    >
      Meta still can&apos;t charge your WhatsApp Business Account, so these messages fail again if you launch now. Fix the payment method at
      Meta, or add funds if you pay by UPI, and send one test message before you launch.
    </Notice>
  )
}
