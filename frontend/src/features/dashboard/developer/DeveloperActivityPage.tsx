import { Activity } from 'lucide-react'
import { useState } from 'react'
import { Button, EmptyState, Input, Skeleton, StatusBadge, choiceHitAreaClasses } from '../../../components/app'
import { failureCodeInfo, failureLabelOf } from '../../../components/app/whatsapp/failureCodes'
import { cn } from '../../../lib/cn'
import { formatDateTime } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { FailureHelpLink } from '../help/FailureHelpLink'
import { actionErrorMessage } from '../settings/ui/hooks'
import { DeveloperFrame } from './components/DeveloperFrame'
import { useApiActivity, type ActivityFilters } from './queries'
import type { ApiRequestRow } from './types'

export const IP_HELP = "This is the address of the server that sent the request, usually your website's server."
export const IP_SOURCE_HELP = "The address as reported by the network. Unknown when it couldn't be confirmed."
/** The IP filter value for requests whose address couldn't be confirmed. */
export const UNKNOWN_IP_FILTER = 'unknown'

const outcomeFilters: { value: ActivityFilters['outcome']; label: string }[] = [
  { value: '', label: 'All' },
  { value: 'accepted', label: 'Accepted' },
  { value: 'refused', label: 'Refused' },
]

const statusLabels: Record<ApiRequestRow['status'], { label: string; tone: 'neutral' | 'green' | 'amber' | 'red' | 'blue' }> = {
  refused: { label: 'Refused', tone: 'red' },
  queued: { label: 'Queued', tone: 'neutral' },
  sending: { label: 'Sending', tone: 'blue' },
  sent: { label: 'Sent', tone: 'blue' },
  delivered: { label: 'Delivered', tone: 'green' },
  read: { label: 'Read', tone: 'green' },
  failed: { label: 'Failed', tone: 'red' },
}

export function DeveloperActivityPage() {
  const [filters, setFilters] = useState<ActivityFilters>({ outcome: '', ip: '' })
  const [ipInput, setIpInput] = useState('')
  const activity = useApiActivity(filters)

  return (
    <DeveloperFrame>
      <section aria-labelledby="api-activity-heading" className="flex flex-col gap-4">
        <div>
          <h2 id="api-activity-heading" className="font-display text-base font-semibold tracking-[-0.01em] text-ink">
            Activity
          </h2>
          <p className="mt-1 text-[13px] text-muted">
            Every request made with your keys in the last 90 days: what was sent, what was refused and why. {IP_HELP}
          </p>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div role="group" aria-label="Show" className="inline-flex w-fit rounded-lg border border-line bg-card p-0.5">
            {outcomeFilters.map((option) => {
              const selected = filters.outcome === option.value
              return (
                <button
                  key={option.label}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => setFilters((current) => ({ ...current, outcome: option.value }))}
                  className={cn(
                    'h-9 rounded-md px-3 text-sm font-medium pointer-coarse:h-11',
                    selected ? 'bg-ink text-paper' : 'text-muted hover:text-ink',
                  )}
                >
                  {option.label}
                </button>
              )
            })}
          </div>
          <div className="flex flex-col gap-1.5">
            <form
              className="flex gap-2"
              role="search"
              aria-label="Filter by IP address"
              onSubmit={(event) => {
                event.preventDefault()
                setFilters((current) => ({ ...current, ip: ipInput.trim() }))
              }}
            >
              <Input
                aria-label="IP address"
                aria-describedby="api-activity-ip-help"
                placeholder="IP address, e.g. 203.0.113.10"
                value={ipInput}
                onChange={(event) => setIpInput(event.target.value)}
                className="w-full sm:w-64"
              />
              <Button type="submit" variant="secondary">
                Filter
              </Button>
              {filters.ip && (
                <Button
                  variant="ghost"
                  onClick={() => {
                    setIpInput('')
                    setFilters((current) => ({ ...current, ip: '' }))
                  }}
                >
                  Clear
                </Button>
              )}
            </form>
            <p id="api-activity-ip-help" className="text-[12px] text-muted">
              {IP_SOURCE_HELP}
            </p>
          </div>
        </div>

        {activity.isPending ? (
          <div className="flex flex-col gap-3" aria-busy="true">
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
          </div>
        ) : activity.isError ? (
          <p className="rounded-xl border border-line bg-card px-4 py-6 text-sm text-muted">{actionErrorMessage(activity.error)}</p>
        ) : activity.items.length === 0 ? (
          <EmptyState
            icon={<Activity className="size-5" aria-hidden="true" />}
            title={filters.outcome || filters.ip ? 'Nothing matches these filters' : 'No requests yet'}
            description="Requests your website makes with an API key show up here within seconds."
          />
        ) : (
          <>
            <ul aria-label="API requests" className="flex flex-col gap-3">
              {activity.items.map((row) => (
                <ActivityRow key={row.id} row={row} onFilterIp={(ip) => {
                  setIpInput(ip)
                  setFilters((current) => ({ ...current, ip }))
                }} />
              ))}
            </ul>
            {activity.hasNextPage && (
              <Button
                variant="secondary"
                className="self-center"
                loading={activity.isFetchingNextPage}
                onClick={() => void activity.fetchNextPage()}
              >
                Load more
              </Button>
            )}
          </>
        )}
      </section>
    </DeveloperFrame>
  )
}

function reasonOf(row: ApiRequestRow): { text: string; code: string } | null {
  if (row.status === 'failed') {
    const entry = failureCodeInfo(row.error_code)
    return { text: entry ? failureLabelOf(entry) : row.error_message || 'Not delivered', code: row.error_code }
  }
  if (row.outcome === 'refused') return { text: row.error_message || row.error_code, code: row.error_code }
  return null
}

function ActivityRow({ row, onFilterIp }: { row: ApiRequestRow; onFilterIp: (ip: string) => void }) {
  const { timeZone } = useWorkspace()
  const status = statusLabels[row.status]
  const reason = reasonOf(row)
  return (
    <li className="rounded-xl border border-line bg-card px-4 py-3 text-[13px]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
        {row.outcome === 'replayed' && <StatusBadge tone="neutral">Repeat, not sent again</StatusBadge>}
        {row.count > 1 && <StatusBadge tone="amber">{`${row.count} requests`}</StatusBadge>}
        <time dateTime={row.created_at} className="text-muted">
          {formatDateTime(row.count > 1 ? row.updated_at : row.created_at, timeZone)}
        </time>
        {row.reference && <span className="font-mono text-ink">{row.reference}</span>}
      </div>

      {reason && (
        <div className="mt-2 flex flex-col gap-0.5">
          <p className="text-ink">
            {reason.text}
            {reason.code && row.status !== 'failed' && <span className="ml-1.5 font-mono text-[12px] text-muted">({reason.code})</span>}
          </p>
          {row.status === 'failed' && <FailureHelpLink code={reason.code} reason={reason.text} className="w-fit" />}
        </div>
      )}

      <dl className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
          <dt className="text-muted">IP</dt>
          <dd className="flex flex-wrap items-center gap-1.5">
            {row.ip ? (
              <button
                type="button"
                onClick={() => onFilterIp(row.ip)}
                title="Show requests from this IP"
                className={cn(choiceHitAreaClasses, 'font-mono text-ink underline decoration-line underline-offset-2 hover:decoration-ink')}
              >
                {row.ip === 'other' ? 'Other addresses' : row.ip}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => onFilterIp(UNKNOWN_IP_FILTER)}
                title="Show requests whose address couldn't be confirmed"
                className={cn(choiceHitAreaClasses, 'text-muted underline decoration-line underline-offset-2 hover:decoration-ink')}
              >
                Unknown
              </button>
            )}
            {row.new_ip && row.ip !== '' && <StatusBadge tone="amber">New IP address</StatusBadge>}
          </dd>
        </div>
        {row.key_name && (
          <div className="flex gap-1.5">
            <dt className="text-muted">Key</dt>
            <dd className="text-ink">
              {row.key_name} <span className="font-mono text-muted">{row.key_prefix}…</span>
            </dd>
          </div>
        )}
        {row.template_name && (
          <div className="flex gap-1.5">
            <dt className="text-muted">Template</dt>
            <dd className="text-ink">
              {row.template_name}
              {row.template_language ? ` (${row.template_language})` : ''}
            </dd>
          </div>
        )}
        {row.phone_masked && (
          <div className="flex gap-1.5">
            <dt className="text-muted">To</dt>
            <dd className="font-mono text-ink">{row.phone_masked}</dd>
          </div>
        )}
        {row.request_id && (
          <div className="flex min-w-0 gap-1.5 sm:col-span-2">
            <dt className="shrink-0 text-muted">Request id</dt>
            <dd className="min-w-0 break-all font-mono text-muted">{row.request_id}</dd>
          </div>
        )}
      </dl>
    </li>
  )
}
