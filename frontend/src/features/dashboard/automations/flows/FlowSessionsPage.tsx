import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { api, unwrap } from '../../../../api/client'
import { errorMessage } from '../../../../api/errors'
import { useCursorQuery } from '../../../../api/pagination'
import { Button, EmptyState, Field, PageHeader, Select, StatusBadge, Table, type Column } from '../../../../components/app'
import { formatDateTime } from '../../../../lib/datetime'
import { useWorkspace } from '../../../../lib/workspace'
import { formatPhone as displayPhone } from '../../contacts/lib/phone'
import { Notice } from '../../campaigns/components/Notice'
import { AutomationsNav } from '../components/AutomationsNav'
import { flowSessionKeys, useFlow, useFlows, type FlowSession, type FlowSessionStatus } from './api'
import { FlowSessionDrawer } from './components/FlowSessionDrawer'
import { sessionSourceLabels, sessionStatusInfo } from './labels'

const statuses = Object.keys(sessionStatusInfo) as FlowSessionStatus[]

/** Session log for one flow (`automations/flows/:id/sessions`) or for every flow (`automations/flows/sessions`). */
export function FlowSessionsPage() {
  const { id } = useParams()
  const { workspaceId, timeZone } = useWorkspace()
  const [flowFilter, setFlowFilter] = useState('')
  const [status, setStatus] = useState<FlowSessionStatus | ''>('')
  const [openId, setOpenId] = useState<string | null>(null)
  const flow = useFlow(workspaceId, id)
  const flows = useFlows(workspaceId)
  const flowId = id ?? flowFilter
  const base = `/app/w/${workspaceId}/automations/flows`

  const sessions = useCursorQuery<FlowSession>({
    queryKey: flowSessionKeys.list(workspaceId, { flow: flowId, status }),
    queryFn: ({ cursor, signal }) =>
      unwrap(
        api.GET('/api/v1/automations/flow-sessions/', {
          params: { query: { flow: flowId || undefined, status: status || undefined, cursor } },
          signal,
        }),
      ),
  })

  const columns: Column<FlowSession>[] = [
    {
      id: 'contact',
      header: 'Contact',
      cell: (session) => (
        <div className="min-w-0">
          <p className="font-medium text-ink">{session.contact.name || displayPhone(session.contact.phone_e164)}</p>
          {session.contact.name && <p className="font-mono text-[12px] text-muted">{displayPhone(session.contact.phone_e164)}</p>}
          {!id && <p className="truncate text-[12px] text-muted sm:hidden">{session.flow.name}</p>}
        </div>
      ),
    },
    ...(id ? [] : [{ id: 'flow', header: 'Flow', hideOnMobile: true, cell: (session: FlowSession) => <span className="text-[13px]">{session.flow.name}</span> }]),
    {
      id: 'status',
      header: 'Status',
      cell: (session) => <StatusBadge tone={sessionStatusInfo[session.status].tone}>{sessionStatusInfo[session.status].label}</StatusBadge>,
    },
    {
      id: 'node',
      header: 'Current step',
      hideOnMobile: true,
      cell: (session) => <span className="font-mono text-[12px] text-ink-2">{session.current_node_id || '—'}</span>,
    },
    {
      id: 'started',
      header: 'Started',
      hideOnMobile: true,
      cell: (session) => <span className="whitespace-nowrap text-[13px]">{formatDateTime(session.created_at, timeZone)}</span>,
    },
    {
      id: 'ended',
      header: 'Ended',
      hideOnMobile: true,
      cell: (session) => (
        <span className="whitespace-nowrap text-[13px] text-muted">{session.ended_at ? formatDateTime(session.ended_at, timeZone) : '—'}</span>
      ),
    },
    { id: 'source', header: 'Source', hideOnMobile: true, cell: (session) => <span className="text-[13px]">{sessionSourceLabels[session.source]}</span> },
    {
      id: 'open',
      header: <span className="sr-only">Details</span>,
      align: 'right',
      cell: (session) => (
        <Button variant="secondary" size="sm" onClick={() => setOpenId(session.id)} aria-label={`Steps of ${session.contact.name || 'this session'}`}>
          Steps
        </Button>
      ),
    },
  ]

  const filtered = Boolean(status || (!id && flowFilter))
  const title = id ? (flow.data ? `${flow.data.name}: sessions` : 'Flow sessions') : 'Flow sessions'

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        eyebrow={
          <Link to={base} className="hover:text-ink">
            Flows
          </Link>
        }
        title={title}
        description="Each time a customer went through a flow: where they are now and every step it took."
        actions={
          id ? (
            <Link to={`${base}/${id}`} className="text-sm text-accent-2 underline-offset-4 hover:underline">
              Open the flow
            </Link>
          ) : null
        }
      />
      <AutomationsNav />

      <div className="grid gap-3 sm:max-w-xl sm:grid-cols-2">
        {!id && (
          <Field label="Flow">
            <Select
              value={flowFilter}
              onChange={(event) => setFlowFilter(event.target.value)}
              options={[{ value: '', label: 'All flows' }, ...(flows.data ?? []).map((item) => ({ value: item.id, label: item.name }))]}
            />
          </Field>
        )}
        <Field label="Status">
          <Select
            value={status}
            onChange={(event) => setStatus(event.target.value as FlowSessionStatus | '')}
            options={[{ value: '', label: 'Any status' }, ...statuses.map((value) => ({ value, label: sessionStatusInfo[value].label }))]}
          />
        </Field>
      </div>

      {sessions.isError ? (
        <Notice tone="error" title="Couldn't load sessions">
          {errorMessage(sessions.error)}
        </Notice>
      ) : (
        <Table
          caption="Flow sessions, newest first"
          columns={columns}
          rows={sessions.items}
          getRowId={(session) => session.id}
          loading={sessions.isPending}
          hasNextPage={sessions.hasNextPage}
          isFetchingNextPage={sessions.isFetchingNextPage}
          onLoadMore={() => void sessions.fetchNextPage()}
          empty={
            filtered ? (
              <EmptyState title="No sessions match these filters" />
            ) : (
              <EmptyState title="No sessions yet" description="A session starts when a customer's message matches an active flow's start, or a rule starts it." />
            )
          }
        />
      )}

      <FlowSessionDrawer sessionId={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}
