import { failureCodeInfo, failureSummary } from '../../../components/app/whatsapp/failureCodes'
import type { CampaignRecipient, CampaignStatus } from './api'

export const skipReasonText: Record<string, string> = {
  opted_out: 'Skipped: this contact opted out of WhatsApp messages from you.',
  not_opted_in: 'Skipped: no marketing opt-in is recorded, and marketing templates need one.',
  invalid: 'Skipped: the phone number is not a valid WhatsApp number.',
  cancelled: 'Skipped: the campaign was cancelled before this message was sent.',
}

/** Meta's throughput code: on a queued recipient it means the message waits and is sent again shortly. */
export const SPEED_LIMIT_CODE = '130429'

export const SPEED_LIMIT_WAITING_TEXT =
  "Waiting: Meta's speed limit. UpChatz sends it again shortly, and the campaign keeps running."

/** On a queued recipient of a paused campaign (the backend's `inbox.retry.HELD_TEXT`). */
export const HELD_TEXT = 'Held: the campaign is paused. It is sent when you resume the campaign.'

/** A queued recipient of a paused campaign: not sent until the campaign is resumed. */
export function isHeld(recipient: Pick<CampaignRecipient, 'status'>, campaignStatus?: CampaignStatus): boolean {
  return campaignStatus === 'paused' && recipient.status === 'queued'
}

/** A queued recipient whose message waits after Meta's speed limit (not failed, not sent yet). */
export function isWaitingForSpeedLimit(recipient: Pick<CampaignRecipient, 'status' | 'error_code'>): boolean {
  return recipient.status === 'queued' && recipient.error_code === SPEED_LIMIT_CODE
}

/**
 * Skip reason or error in plain language; empty when there is nothing to explain. Error codes use the
 * shared list (`failureCodes.ts`), the same words as the inbox and analytics.
 */
export function recipientDetail(
  recipient: Pick<CampaignRecipient, 'status' | 'skip_reason' | 'error_code'>,
  campaignStatus?: CampaignStatus,
): string {
  if (recipient.status === 'skipped') {
    if (!recipient.skip_reason) return 'Skipped.'
    return skipReasonText[recipient.skip_reason] ?? `Skipped: ${recipient.skip_reason.replace(/_/g, ' ')}.`
  }
  if (isHeld(recipient, campaignStatus)) return HELD_TEXT
  if (isWaitingForSpeedLimit(recipient)) return SPEED_LIMIT_WAITING_TEXT
  if (recipient.error_code) {
    const entry = failureCodeInfo(recipient.error_code)
    if (!entry) return `Meta returned error ${recipient.error_code}.`
    const summary = failureSummary(entry)
    return `${summary}${summary.endsWith('.') ? '' : '.'} ${entry.explanation}`
  }
  return ''
}
