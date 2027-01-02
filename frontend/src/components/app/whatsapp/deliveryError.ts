/**
 * Plain-language copy for a failed outbound message (`Message.error_code`): Meta's Cloud API error
 * codes and UpChatz's own codes, from the shared list in `failureCodes.ts`. Anything unknown falls
 * back to Meta's own message, and links to the help guide's "Another code" section on its overview.
 */
import { failureCodeInfo, failureHelpAnchor, failureSummary } from './failureCodes'

export type DeliveryError = {
  /** "Not delivered: …" (or "Not sent: …") for the bubble. */
  summary: string
  action?: string
  /** True when the code was recognised (Meta's raw message isn't needed). */
  known: boolean
  /** True when UpChatz stopped the message itself (no WhatsApp/Meta error code to show). */
  notSent?: boolean
  /**
   * Section of the failed-message guide that explains the code, on the page `failureHelpSlug(code)` names
   * (the page of its cause, such as /help/failed-customer-number/, or the overview for codes not listed).
   */
  anchor: string
}

export function describeDeliveryError(code: string | null | undefined, message?: string | null): DeliveryError {
  const anchor = failureHelpAnchor(code)
  const entry = failureCodeInfo(code)
  if (entry) {
    const ours = (entry.outcome ?? 'not_delivered') !== 'not_delivered'
    return { summary: failureSummary(entry), action: entry.explanation, known: true, ...(ours ? { notSent: true } : {}), anchor }
  }
  const detail = message?.trim()
  return { summary: detail ? `Not delivered: ${detail}` : 'Not delivered.', known: false, anchor }
}
