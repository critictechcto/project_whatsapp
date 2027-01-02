import { X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, unwrap } from '../../../../api/client'
import { errorMessage } from '../../../../api/errors'
import { useCursorQuery } from '../../../../api/pagination'
import { EmptyState, StatusBadge, statusInfo, Table, Tabs, type Column, type TabOption } from '../../../../components/app'
import { describeDeliveryError } from '../../../../components/app/whatsapp/deliveryError'
import { failureCodeInfo, failureCodeLabel, isNotConfirmedCode } from '../../../../components/app/whatsapp/failureCodes'
import { formatDateTime } from '../../../../lib/datetime'
import { useWorkspace } from '../../../../lib/workspace'
import { FailureHelpLink } from '../../help/FailureHelpLink'
import { campaignKeys, recipientStatuses, type CampaignRecipient, type CampaignStatus, type RecipientStatus } from '../api'
import { recipientDetail } from '../recipientText'
import { Notice } from './Notice'

type Filter = 'all' | RecipientStatus

const filters: readonly TabOption<Filter>[] = [
  { value: 'all', label: 'All' },
  ...recipientStatuses.map((status) => ({ value: status, label: statusInfo(status).label })),
]

export function RecipientsTable({
  campaignId,
  campaignStatus,
  errorCode = null,
  onErrorCodeChange,
}: {
  campaignId: string
  campaignStatus: CampaignStatus
  /** Only failed recipients with this error code (chosen in "Why messages failed"). */
  errorCode?: string | null
  onErrorCodeChange?: (code: string | null) => void
}) {
  const { workspaceId, timeZone } = useWorkspace()
  const [chosen, setChosen] = useState<Filter>('all')
  const filter: Filter = errorCode ? 'failed' : chosen
  const status = filter === 'all' ? undefined : filter
  const code = errorCode ?? undefined
  const sectionRef = useRef<HTMLElement>(null)

  // A reason chosen above: show the list it filters.
  useEffect(() => {
    if (errorCode) sectionRef.current?.scrollIntoView({ block: 'start' })
  }, [errorCode])

  const recipients = useCursorQuery<CampaignRecipient>({
    queryKey: campaignKeys.custom(workspaceId, 'recipients', campaignId, { status, error_code: code }),
    queryFn: ({ cursor, signal }) =>
      unwrap(
        api.GET('/api/v1/campaigns/{id}/recipients/', {
          params: { path: { id: campaignId }, query: { status, error_code: code, cursor } },
          signal,
        }),
      ),
  })

  const columns: Column<CampaignRecipient>[] = [
    {
      id: 'contact',
      header: 'Contact',
      cell: (recipient) => (
        <div className="min-w-0">
          <p className="truncate font-medium text-ink">{recipient.contact.name || recipient.contact.phone_e164}</p>
          {recipient.contact.name && <p className="font-mono text-[12px] text-muted">{recipient.contact.phone_e164}</p>}
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      cell: (recipient) =>
        recipient.status === 'failed' && isNotConfirmedCode(recipient.error_code) ? (
          <StatusBadge tone="amber">Not confirmed</StatusBadge>
        ) : (
          <StatusBadge status={recipient.status} />
        ),
    },
    {
      id: 'detail',
      header: 'Details',
      className: 'min-w-56',
      cell: (recipient) => {
        const detail = recipientDetail(recipient)
        const failure = recipient.status === 'failed' && recipient.error_code ? describeDeliveryError(recipient.error_code) : null
        return detail ? (
          <span className="text-[13px] leading-5 text-ink-2">
            {detail}
            {failure && !failure.notSent && <span className="ml-1.5 font-mono text-[11.5px] text-muted">({recipient.error_code})</span>}
            {failure && (
              <span className="mt-1 block">
                <FailureHelpLink code={recipient.error_code} reason={failure.summary} />
              </span>
            )}
          </span>
        ) : (
          <span className="text-muted">—</span>
        )
      },
    },
    {
      id: 'updated',
      header: 'Updated',
      hideOnMobile: true,
      cell: (recipient) => <span className="text-[13px] text-muted">{formatDateTime(recipient.updated_at, timeZone)}</span>,
    },
  ]

  const notStarted = campaignStatus === 'draft' || campaignStatus === 'scheduled'

  return (
    <section ref={sectionRef} aria-labelledby="campaign-recipients-heading" className="flex scroll-mt-20 flex-col gap-3">
      <h2 id="campaign-recipients-heading" className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
        Recipients
      </h2>
      <Tabs
        label="Filter recipients by status"
        items={filters}
        value={filter}
        onValueChange={(value) => {
          onErrorCodeChange?.(null)
          setChosen(value)
        }}
      />
      {errorCode && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-ink-2">
          {isNotConfirmedCode(errorCode) ? (
            <span>Not confirmed ({failureCodeLabel(failureCodeInfo(errorCode), errorCode)}) only.</span>
          ) : (
            <span>
              Failed with code <span className="font-mono text-ink">{errorCode}</span> only.
            </span>
          )}
          <button
            type="button"
            onClick={() => {
              setChosen('failed')
              onErrorCodeChange?.(null)
            }}
            className="touch-target inline-flex items-center gap-1 font-medium text-accent-2 underline underline-offset-2 hover:text-accent"
          >
            <X className="size-3.5" aria-hidden="true" />
            Show every failed recipient
          </button>
        </p>
      )}
      {recipients.isError ? (
        <Notice tone="error" title="Couldn't load recipients">
          {errorMessage(recipients.error)}
        </Notice>
      ) : (
        <Table
          caption="Campaign recipients"
          columns={columns}
          rows={recipients.items}
          getRowId={(recipient) => recipient.id}
          loading={recipients.isPending}
          hasNextPage={recipients.hasNextPage}
          isFetchingNextPage={recipients.isFetchingNextPage}
          onLoadMore={() => void recipients.fetchNextPage()}
          empty={
            notStarted ? (
              <EmptyState title="No recipients yet" description="The audience is locked in and listed here when the campaign starts sending." />
            ) : (
              <EmptyState title="No recipients with this status" />
            )
          }
        />
      )}
    </section>
  )
}
