import type { Schemas } from '../../../api/types'
import { failureCodeInfo, type FailureCode } from '../../../components/app/whatsapp/failureCodes'

type Reason = Schemas['CampaignFailureReason']

/** Id of the campaign page's "Why messages failed" section, so an alert can link to it. */
export const FAILURE_REASONS_ID = 'failure-reasons'

export type FailureGroup = {
  /** The shared entry explaining these codes; undefined for a code the dashboard doesn't list. */
  entry?: FailureCode
  /** Meta's codes (or UpChatz's) in this group, largest first, each with its own count. */
  codes: Reason[]
  count: number
}

/**
 * Groups the per-code counts by the entries of the shared code list (failureCodes.ts), keeping every
 * code and its count visible. Codes the list doesn't know stay on their own. Largest group first.
 */
export function groupFailureReasons(reasons: readonly Reason[]): FailureGroup[] {
  const groups = new Map<string, FailureGroup>()
  for (const reason of reasons) {
    const entry = failureCodeInfo(reason.error_code)
    const key = entry ? `entry:${entry.anchor}:${entry.codes[0]}` : `code:${reason.error_code}`
    const group = groups.get(key) ?? { entry, codes: [], count: 0 }
    group.codes.push(reason)
    group.count += reason.count
    groups.set(key, group)
  }
  return [...groups.values()].sort((a, b) => b.count - a.count || a.codes[0].error_code.localeCompare(b.codes[0].error_code))
}
