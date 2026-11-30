import { CircleAlert, CircleCheck, TriangleAlert, X } from 'lucide-react'
import { Button } from '../../../../../components/app'
import type { FlowIssue } from '../api'
import { sortIssues } from './checks'

type IssuesPanelProps = {
  issues: readonly FlowIssue[]
  /** Label of the step an issue points to. */
  nodeLabel: (nodeId: string) => string | null
  onSelect: (nodeId: string) => void
  onClose: () => void
}

export function IssuesPanel({ issues, nodeLabel, onSelect, onClose }: IssuesPanelProps) {
  const sorted = sortIssues(issues)
  const errors = issues.filter((issue) => issue.severity === 'error').length
  const warnings = issues.length - errors
  const summary = !issues.length
    ? 'No problems found'
    : [errors && `${errors} ${errors === 1 ? 'error' : 'errors'}`, warnings && `${warnings} ${warnings === 1 ? 'warning' : 'warnings'}`].filter(Boolean).join(', ')

  return (
    <section aria-label="Problems" className="flex max-h-64 min-h-0 flex-col border-t border-line bg-card">
      <div className="flex items-center justify-between gap-2 px-4 py-2">
        <h2 className="flex items-center gap-2 text-[13px] font-medium text-ink">
          {issues.length ? <CircleAlert className="size-4 text-signal" aria-hidden="true" /> : <CircleCheck className="size-4 text-accent" aria-hidden="true" />}
          {summary}
        </h2>
        <Button variant="ghost" size="icon-sm" aria-label="Close problems" icon={<X className="size-4" aria-hidden="true" />} onClick={onClose} />
      </div>
      {sorted.length > 0 && (
        <ul className="min-h-0 overflow-y-auto px-2 pb-2">
          {sorted.map((issue, index) => {
            const label = issue.node_id ? nodeLabel(issue.node_id) : null
            const Icon = issue.severity === 'error' ? CircleAlert : TriangleAlert
            const content = (
              <>
                <Icon className={issue.severity === 'error' ? 'mt-0.5 size-4 shrink-0 text-signal' : 'mt-0.5 size-4 shrink-0 text-amber'} aria-label={issue.severity === 'error' ? 'Error' : 'Warning'} />
                <span className="min-w-0">
                  <span className="block text-[13px] text-ink">{issue.message}</span>
                  {label && <span className="block font-mono text-[12px] text-muted">{label}</span>}
                </span>
              </>
            )
            return (
              <li key={`${issue.code}-${issue.node_id ?? ''}-${index}`}>
                {issue.node_id && label ? (
                  <button
                    type="button"
                    onClick={() => onSelect(issue.node_id as string)}
                    className="flex min-h-11 w-full items-start gap-2 rounded-md px-2 py-1.5 text-left hover:bg-paper-2 focus-visible:outline-2 focus-visible:outline-accent"
                  >
                    {content}
                  </button>
                ) : (
                  <div className="flex items-start gap-2 px-2 py-1.5">{content}</div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
