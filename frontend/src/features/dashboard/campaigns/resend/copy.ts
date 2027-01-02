import type { Schemas } from '../../../../api/types'
import { failureCodeInfo, failureLabelOf } from '../../../../components/app/whatsapp/failureCodes'
import type { CampaignStatus } from '../api'

export type ResendPreview = Schemas['ResendFailedPreview']
export type ResendIncluded = Schemas['ResendIncluded']
export type ResendLeftOut = Schemas['ResendLeftOut']
export type ResendFix = Schemas['ResendFixEnum']
export type LeftOutReason = Schemas['ResendLeftOutReasonEnum']

/** Campaigns whose failed contacts can be resent (docs/contracts/campaign-resend.md). */
export const RESENDABLE_STATUSES: readonly CampaignStatus[] = ['completed', 'failed', 'cancelled']

export function canResend(status: CampaignStatus, failed: number): boolean {
  return failed > 0 && RESENDABLE_STATUSES.includes(status)
}

/** Why failed contacts are left out of the new draft, in the API's order. */
export const leftOutCopy: Record<LeftOutReason, { label: string; detail: string }> = {
  opted_out: { label: 'Opted out', detail: 'They asked not to get your messages.' },
  unconfirmed: {
    label: 'May have been delivered',
    detail: "UpChatz couldn't confirm these weren't sent, so they aren't sent twice. Ask the customer first if you want to send again.",
  },
  cannot_help: {
    label: "Sending again won't help",
    detail: "Meta would give the same error, for example the number isn't on WhatsApp or the customer stopped your marketing messages.",
  },
  not_opted_in: { label: 'No marketing opt-in', detail: "Marketing templates need the customer's recorded agreement first." },
  invalid: { label: 'No WhatsApp number', detail: 'The contact has no WhatsApp number saved.' },
  already_resent: {
    label: 'In another resend',
    detail: 'A resend of this campaign already reached them or is sending to them, or they are in another resend draft of it.',
  },
  wait_24_hours: {
    label: 'Wait 24 hours',
    detail: 'Meta held these back for the customer (error 131049). Wait at least 24 hours after it before you send again.',
  },
  over_limit: {
    label: 'More than 5,000',
    detail: 'A draft takes up to 5,000 contacts. Once this one is sent, resend again for the rest.',
  },
  no_longer_failed: {
    label: 'Got it or still in progress',
    detail: 'An earlier message to them was delivered, or is still on its way or waiting, so it is not sent again.',
  },
  contact_deleted: {
    label: 'Contact deleted',
    detail: 'The contact was deleted after the draft was made.',
  },
}

/** "Fix this first: …" for failures whose cause the seller fixes before launching. */
export const fixCopy: Record<ResendFix, string> = {
  payment: 'fix the payment method at Meta, or add funds if you pay by UPI. Until then these fail again.',
  template: 'edit the template, or wait for Meta to approve it again.',
  values: "check the contacts' details and the fallback values in the Personalise step.",
  account: 'check the account status in WhatsApp Manager. Meta may need to lift a limit first.',
  number: 'check the number on the WhatsApp page and in WhatsApp Manager.',
  connection: 'connect the number again on the WhatsApp page.',
  file: 'upload the header file again in the Personalise step.',
  file_type: "WhatsApp didn't accept the header file, so the same file fails again. Choose a different file, for example another file type, in the Personalise step.",
  plan: 'choose a plan that includes campaigns.',
}

/** Left-out rows grouped by reason, in the API's reason order, each with its codes. */
export function groupLeftOut(rows: readonly ResendLeftOut[]) {
  const order = Object.keys(leftOutCopy) as LeftOutReason[]
  return order
    .map((reason) => {
      const matching = rows.filter((row) => row.reason === reason)
      const availableAt = matching
        .map((row) => row.available_at)
        .filter((value): value is string => Boolean(value))
        .sort()
        .at(-1)
      return { reason, rows: matching, count: matching.reduce((sum, row) => sum + row.count, 0), availableAt }
    })
    .filter((group) => group.count > 0)
}

/** A failure code as a label: the shared list's words, or the bare code. */
export function codeLabel(code: string): string {
  const entry = failureCodeInfo(code)
  if (entry) return failureLabelOf(entry)
  return code ? `Meta returned error ${code}` : 'Meta gave no error code'
}

/** "3 contacts were left out because they no longer qualify …", for a launched resend. */
export function resendDroppedText(total: number): string {
  return `${total === 1 ? '1 contact was' : `${total.toLocaleString('en-IN')} contacts were`} left out because they no longer qualify, for example they got it in the meantime.`
}
