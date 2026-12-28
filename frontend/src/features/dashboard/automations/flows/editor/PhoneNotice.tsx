import { ArrowLeft, Monitor } from 'lucide-react'
import { Link } from 'react-router'
import { Button, StatusBadge } from '../../../../../components/app'
import type { Flow, FlowIssue } from '../api'
import { sortIssues } from './checks'
import { useHeaderUploadsBusy } from '../../../inbox/headerUploads'

type PhoneNoticeProps = {
  flow: Flow
  backTo: string
  readOnly: boolean
  busy: { publishing: boolean; toggling: boolean }
  onPublish: () => void
  onToggleActive: () => void
  issues: readonly FlowIssue[] | null
}

/** Below md: the canvas needs room, so phones get the flow's status and its publish controls only. */
export function PhoneNotice({ flow, backTo, readOnly, busy, onPublish, onToggleActive, issues }: PhoneNoticeProps) {
  const uploading = useHeaderUploadsBusy()
  return (
    <section aria-label="Flow on a small screen" className="flex flex-col gap-5 px-4 py-6">
      <Link to={backTo} className="touch-target inline-flex items-center gap-1.5 self-start text-sm text-ink-2 underline-offset-4 hover:underline">
        <ArrowLeft className="size-4" aria-hidden="true" />
        Flows
      </Link>
      <div className="flex flex-col gap-2">
        <h1 className="font-display text-2xl font-semibold tracking-tight text-ink">{flow.name}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={flow.status} />
          {flow.has_unpublished_changes && flow.published_version && <StatusBadge tone="amber">Unpublished changes</StatusBadge>}
        </div>
      </div>
      <div className="flex items-start gap-3 rounded-xl border border-line bg-card p-4 text-sm text-ink-2">
        <Monitor className="mt-0.5 size-5 shrink-0 text-muted" aria-hidden="true" />
        <p>Open this on a larger screen to edit the flow.</p>
      </div>
      {!readOnly && (
        <div className="flex flex-col gap-2">
          <Button loading={busy.publishing} disabled={uploading} onClick={onPublish} className="min-h-11">
            Publish
          </Button>
          {flow.published_version && (
            <Button variant="secondary" loading={busy.toggling} onClick={onToggleActive} className="min-h-11">
              {flow.status === 'active' ? 'Pause' : 'Activate'}
            </Button>
          )}
        </div>
      )}
      {issues && issues.length > 0 && (
        <ul aria-label="Problems" className="flex flex-col gap-1.5">
          {sortIssues(issues).map((issue, index) => (
            <li
              key={`${issue.code}-${index}`}
              className={issue.severity === 'error' ? 'rounded-md bg-signal-soft/70 px-3 py-2 text-[13px] text-signal' : 'rounded-md bg-amber-soft/70 px-3 py-2 text-[13px] text-amber'}
            >
              {issue.message}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
