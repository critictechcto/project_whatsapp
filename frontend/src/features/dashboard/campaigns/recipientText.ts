import { failureCodeInfo, failureSummary } from '../../../components/app/whatsapp/failureCodes'
import type { CampaignRecipient } from './api'

export const skipReasonText: Record<string, string> = {
  opted_out: 'Skipped: this contact opted out of WhatsApp messages from you.',
  not_opted_in: 'Skipped: no marketing opt-in is recorded, and marketing templates need one.',
  invalid: 'Skipped: the phone number is not a valid WhatsApp number.',
  // A resend skips a contact that no longer qualifies when its batch is sent (campaign-resend.md).
  no_longer_failed: 'Skipped: an earlier message of this campaign reached them or is still on its way, so it was not sent again.',
  already_resent: 'Skipped: another resend of this campaign already reached them or is sending to them.',
  unconfirmed: "Skipped: an earlier message of this campaign may have reached them (UpChatz couldn't confirm it), so it was not sent again.",
  cannot_help: 'Skipped: Meta would give the same error again, for example the number is not on WhatsApp.',
  wait_24_hours: 'Skipped: Meta asked to wait 24 hours before messaging this customer again (error 131049).',
}

/**
 * Skip reason or error in plain language; empty when there is nothing to explain. Error codes use the
 * shared list (`failureCodes.ts`), the same words as the inbox and analytics.
 */
export function recipientDetail(recipient: Pick<CampaignRecipient, 'status' | 'skip_reason' | 'error_code'>): string {
  if (recipient.status === 'skipped') {
    if (!recipient.skip_reason) return 'Skipped.'
    return skipReasonText[recipient.skip_reason] ?? `Skipped: ${recipient.skip_reason.replace(/_/g, ' ')}.`
  }
  if (recipient.error_code) {
    const entry = failureCodeInfo(recipient.error_code)
    if (!entry) return `Meta returned error ${recipient.error_code}.`
    const summary = failureSummary(entry)
    return `${summary}${summary.endsWith('.') ? '' : '.'} ${entry.explanation}`
  }
  return ''
}
