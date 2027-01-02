import { useQuery } from '@tanstack/react-query'
import { Filter, RotateCcw } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { Link, useLocation } from 'react-router'
import { api, unwrap } from '../../../../api/client'
import { errorMessage } from '../../../../api/errors'
import { failureLabelOf, isUpchatzCode } from '../../../../components/app/whatsapp/failureCodes'
import { cn } from '../../../../lib/cn'
import { formatDateTime } from '../../../../lib/datetime'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import { FailureHelpLink } from '../../help/FailureHelpLink'
import { campaignKeys } from '../api'
import { FAILURE_REASONS_ID, groupFailureReasons, type FailureGroup } from '../failureReasons'
import { Notice } from './Notice'

function groupLabel(group: FailureGroup): string {
  if (group.entry) return failureLabelOf(group.entry)
  const code = group.codes[0].error_code
  return code ? `Meta returned error ${code}` : 'Meta gave no error code'
}

/**
 * "Why messages failed": how many of the campaign's recipients failed for each reason, counted by
 * the API over every failed recipient (not only the loaded page), largest first. Choosing a code
 * shows only those recipients in the table below.
 */
export function FailureReasons({
  campaignId,
  failed,
  selectedCode,
  onSelectCode,
  onResend,
}: {
  campaignId: string
  /** The campaign's failed count: the section only loads when there are failures. */
  failed: number
  selectedCode: string | null
  onSelectCode: (code: string | null) => void
  /** "Resend to these N" for one code; omitted when the campaign can't be resent or the member can't. */
  onResend?: (code: string) => void
}) {
  const { workspaceId } = useWorkspace()
  const { hash } = useLocation()
  const sectionRef = useRef<HTMLElement>(null)
  const reasons = useQuery({
    // Under the recipients key, so campaign progress refreshes it with the table.
    queryKey: campaignKeys.custom(workspaceId, 'recipients', campaignId, 'failure-reasons'),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/campaigns/{id}/failure-reasons/', { params: { path: { id: campaignId } }, signal })),
    enabled: failed > 0,
  })

  // Opened from an alert's "See why": bring the section into view once it has loaded.
  const loaded = Boolean(reasons.data)
  useEffect(() => {
    if (loaded && hash === `#${FAILURE_REASONS_ID}`) sectionRef.current?.scrollIntoView({ block: 'start' })
  }, [loaded, hash])

  if (failed <= 0) return null
  const groups = reasons.data ? groupFailureReasons(reasons.data.reasons) : []

  return (
    <section
      ref={sectionRef}
      id={FAILURE_REASONS_ID}
      aria-labelledby="campaign-failures-heading"
      className="flex scroll-mt-20 flex-col gap-3"
    >
      <div>
        <h2 id="campaign-failures-heading" className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
          Why messages failed
        </h2>
        <p className="mt-1 text-[13px] text-muted">
          {reasons.data
            ? `${formatNumber(reasons.data.total_failed)} failed, by the reason Meta gave. Largest first.`
            : 'The reasons Meta gave, largest first.'}
        </p>
      </div>
      {reasons.isError ? (
        <Notice tone="error" title="Couldn't load the reasons">
          {errorMessage(reasons.error)}
        </Notice>
      ) : reasons.isPending ? (
        <div className="h-24 animate-pulse rounded-xl border border-line bg-card" aria-busy="true" aria-label="Loading the reasons" />
      ) : (
        <ul className="flex flex-col divide-y divide-line-2 overflow-hidden rounded-xl border border-line bg-card">
          {groups.map((group) => (
            <FailureGroupRow
              key={group.codes[0].error_code}
              group={group}
              selectedCode={selectedCode}
              onSelectCode={onSelectCode}
              onResend={onResend}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

function FailureGroupRow({
  group,
  selectedCode,
  onSelectCode,
  onResend,
}: {
  group: FailureGroup
  selectedCode: string | null
  onSelectCode: (code: string | null) => void
  onResend?: (code: string) => void
}) {
  const { timeZone, workspaceId } = useWorkspace()
  const label = groupLabel(group)
  const showCodes = group.codes.some((reason) => reason.error_code && !isUpchatzCode(reason.error_code))
  return (
    <li className="flex flex-col gap-2 px-4 py-3.5 sm:flex-row sm:gap-4 sm:px-5">
      <p className="shrink-0 font-display text-2xl font-semibold tabular-nums tracking-[-0.02em] text-ink sm:w-16">
        {formatNumber(group.count)}
        <span className="sr-only"> failed:</span>
      </p>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{label}</p>
        {showCodes && (
          <p className="mt-0.5 font-mono text-[12px] text-muted">
            {group.codes.length === 1
              ? `Meta code ${group.codes[0].error_code}`
              : `Meta codes ${group.codes.map((reason) => `${reason.error_code || 'none'} (${formatNumber(reason.count)})`).join(', ')}`}
          </p>
        )}
        <p className="mt-1 text-[13px] leading-5 text-ink-2">
          {group.entry?.explanation ?? 'UpChatz has no explanation for this code yet. The help guide says what to do with a code that isn’t listed.'}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
          <FailureHelpLink code={group.codes[0].error_code} reason={label} />
          {group.codes.some((reason) => !reason.error_code) && (
            <span className="text-[12px] text-muted">Without a code these can’t be listed on their own: choose Failed in the recipients list.</span>
          )}
          {group.codes
            .filter((reason) => reason.error_code)
            .map((reason) => {
              const selected = selectedCode === reason.error_code
              return (
                <button
                  key={reason.error_code}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onSelectCode(selected ? null : reason.error_code)}
                  className={cn(
                    'touch-target inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[12px] font-medium pointer-coarse:text-[13px]',
                    selected ? 'border-ink bg-ink text-paper' : 'border-line bg-paper text-ink hover:border-ink/40',
                  )}
                >
                  <Filter className="size-3.5 shrink-0" aria-hidden="true" />
                  {selected
                    ? 'Showing these recipients'
                    : group.codes.length === 1
                      ? `Show these ${formatNumber(reason.count)}`
                      : `Show code ${reason.error_code} (${formatNumber(reason.count)})`}
                  <span className="sr-only">{` in the recipients list: ${label}`}</span>
                </button>
              )
            })}
          {onResend &&
            group.codes
              .filter((reason) => reason.error_code)
              .map((reason) => {
                const key = `resend-${reason.error_code}`
                const classes =
                  'touch-target inline-flex items-center gap-1 rounded-md border border-line bg-paper px-2 py-1 text-[12px] font-medium text-ink hover:border-ink/40 pointer-coarse:text-[13px]'
                // The family already has an open draft for this code: open it, not a new one.
                if (reason.resend_draft_id) {
                  return (
                    <Link key={key} to={`/app/w/${workspaceId}/campaigns/${reason.resend_draft_id}/edit?step=review`} className={classes}>
                      <RotateCcw className="size-3.5 shrink-0" aria-hidden="true" />
                      Open the resend draft
                      <span className="sr-only">{`: ${label}`}</span>
                    </Link>
                  )
                }
                // The same count as the resend preview for this code (the API counts both alike).
                if (reason.resend_count > 0) {
                  return (
                    <button key={key} type="button" onClick={() => onResend(reason.error_code)} className={classes}>
                      <RotateCcw className="size-3.5 shrink-0" aria-hidden="true" />
                      {group.codes.length === 1
                        ? `Resend to these ${formatNumber(reason.resend_count)}`
                        : `Resend code ${reason.error_code} (${formatNumber(reason.resend_count)})`}
                      <span className="sr-only">{`: ${label}`}</span>
                    </button>
                  )
                }
                if (reason.resend_available_at) {
                  return (
                    <span key={key} className="text-[12px] text-muted">
                      Can be resent from {formatDateTime(reason.resend_available_at, timeZone)}
                    </span>
                  )
                }
                return null
              })}
        </div>
      </div>
    </li>
  )
}
