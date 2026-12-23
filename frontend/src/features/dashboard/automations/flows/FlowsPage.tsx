import { useMutation, useQueryClient } from '@tanstack/react-query'
import { GitBranch, MoreHorizontal, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { errorMessage, isApiError } from '../../../../api/errors'
import { Button, DropdownMenu, EmptyState, PageHeader, StatusBadge, Table, useToast, type Column, type MenuEntry } from '../../../../components/app'
import { formatRelative } from '../../../../lib/datetime'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import { usePlanFeature } from '../../billing/planFeature'
import { Notice } from '../../campaigns/components/Notice'
import { ConfirmDialog } from '../../campaigns/components/ConfirmDialog'
import { usePhoneNumbers } from '../api'
import { AutomationsNav } from '../components/AutomationsNav'
import { flowKeys, flowRequests, flowSessionKeys, flowsListKey, sortFlows, useFlows, type Flow } from './api'
import { FlowsUpgradePanel } from './components/FlowsUpgradePanel'
import { NewFlowDialog } from './components/NewFlowDialog'
import { flowStatusInfo, triggerSummary } from './labels'

type Toggle = { flow: Flow; action: 'pause' | 'activate' }

export function FlowsPage() {
  const { workspaceId, can } = useWorkspace()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { toast } = useToast()
  const flows = useFlows(workspaceId)
  const phones = usePhoneNumbers(workspaceId)
  const feature = usePlanFeature('chatbot_flows')
  const [gated, setGated] = useState(false)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<Flow | null>(null)
  const canManage = can('admin')
  // Before the trial is paid (`trial_required`) the automations nav explains why nothing runs.
  const trialRequired = feature === 'trial_required'
  const planMissing = feature === 'missing' || trialRequired || gated
  const base = `/app/w/${workspaceId}/automations/flows`
  const list = flows.data ?? []

  const replaceInList = (saved: Flow) =>
    queryClient.setQueryData<Flow[]>(flowsListKey(workspaceId), (current) =>
      current ? sortFlows(current.map((flow) => (flow.id === saved.id ? saved : flow))) : current,
    )

  const toggle = useMutation({
    mutationFn: ({ flow, action }: Toggle) => (action === 'pause' ? flowRequests.pause(flow.id) : flowRequests.activate(flow.id)),
    onSuccess: (saved, { action }) => {
      replaceInList(saved)
      queryClient.setQueryData(flowKeys.detail(workspaceId, saved.id), saved)
      toast({ title: action === 'pause' ? `“${saved.name}” paused` : `“${saved.name}” is active` })
    },
    onError: (error, { action }) => {
      if (isApiError(error, 'feature_not_available')) {
        setGated(true)
        toast({ title: "Couldn't turn the flow on", description: "Chatbot flows aren't included in your plan." })
        return
      }
      toast({ title: action === 'pause' ? "Couldn't pause the flow" : "Couldn't turn the flow on", description: errorMessage(error) })
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: flowKeys.all(workspaceId) })
      void queryClient.invalidateQueries({ queryKey: flowSessionKeys.all(workspaceId) })
    },
  })

  const remove = useMutation({
    mutationFn: (flow: Flow) => flowRequests.remove(flow.id),
    onSuccess: (_result, flow) => {
      queryClient.setQueryData<Flow[]>(flowsListKey(workspaceId), (current) => current?.filter((item) => item.id !== flow.id))
      queryClient.removeQueries({ queryKey: flowKeys.detail(workspaceId, flow.id) })
      setDeleting(null)
      toast({ title: 'Flow deleted' })
    },
    onError: (error) => toast({ title: "Couldn't delete the flow", description: errorMessage(error) }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: flowKeys.all(workspaceId) })
      void queryClient.invalidateQueries({ queryKey: flowSessionKeys.all(workspaceId) })
    },
  })

  const phoneLabel = (id: string | null | undefined) =>
    !id ? 'All numbers' : (phones.data?.find((phone) => phone.id === id)?.display_phone_number ?? 'Removed number')

  function rowActions(flow: Flow): MenuEntry[] {
    const items: MenuEntry[] = [
      { id: 'open', label: canManage ? 'Open editor' : 'Open', onSelect: () => navigate(`${base}/${flow.id}`) },
      { id: 'sessions', label: 'View sessions', onSelect: () => navigate(`${base}/${flow.id}/sessions`) },
    ]
    if (!canManage) return items
    if (flow.status === 'active') {
      items.push({ id: 'pause', label: 'Pause', onSelect: () => toggle.mutate({ flow, action: 'pause' }), disabled: toggle.isPending })
    } else if (flow.status === 'paused') {
      items.push({ id: 'activate', label: 'Turn on', onSelect: () => toggle.mutate({ flow, action: 'activate' }), disabled: toggle.isPending })
    }
    items.push({ type: 'separator', id: 'sep' }, { id: 'delete', label: 'Delete', danger: true, onSelect: () => setDeleting(flow) })
    return items
  }

  const columns: Column<Flow>[] = [
    {
      id: 'name',
      header: 'Flow',
      cell: (flow) => (
        <div className="min-w-0">
          <Link to={`${base}/${flow.id}`} className="font-medium text-ink underline-offset-4 hover:underline">
            {flow.name}
          </Link>
          <p className="truncate text-[12px] text-muted">{triggerSummary(flow)}</p>
          {flow.status !== 'draft' && flow.has_unpublished_changes && <p className="text-[12px] text-amber">Unpublished changes</p>}
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      cell: (flow) => <StatusBadge tone={flowStatusInfo[flow.status].tone}>{flowStatusInfo[flow.status].label}</StatusBadge>,
    },
    { id: 'scope', header: 'Number', hideOnMobile: true, cell: (flow) => <span className="text-[13px]">{phoneLabel(flow.phone_number_id)}</span> },
    {
      id: 'live',
      header: 'Live',
      align: 'right',
      hideOnMobile: true,
      cell: (flow) =>
        flow.live_sessions > 0 ? (
          <Link
            to={`${base}/${flow.id}/sessions`}
            aria-label={`${flow.live_sessions} live sessions in ${flow.name}`}
            className="font-mono text-accent-2 underline-offset-4 hover:underline"
          >
            {formatNumber(flow.live_sessions)}
          </Link>
        ) : (
          <span className="font-mono text-muted">0</span>
        ),
    },
    { id: 'runs', header: 'Runs', align: 'right', hideOnMobile: true, cell: (flow) => <span className="font-mono">{formatNumber(flow.run_count)}</span> },
    {
      id: 'last',
      header: 'Last started',
      hideOnMobile: true,
      cell: (flow) => <span className="text-[13px] text-muted">{flow.last_triggered_at ? formatRelative(flow.last_triggered_at) : 'Never'}</span>,
    },
    {
      id: 'actions',
      header: <span className="sr-only">Actions</span>,
      align: 'right',
      className: 'w-14',
      cell: (flow) => (
        <DropdownMenu
          trigger={<MoreHorizontal className="size-4" aria-hidden="true" />}
          triggerLabel={`Actions for “${flow.name}”`}
          triggerSize="icon-sm"
          items={rowActions(flow)}
        />
      ),
    },
  ]

  const newFlow =
    canManage && !planMissing ? (
      <Button icon={<Plus className="size-4" aria-hidden="true" />} onClick={() => setCreating(true)}>
        New flow
      </Button>
    ) : null

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Flows"
        description="Chatbots that ask questions, wait for replies and branch on what customers pick."
        actions={newFlow}
      />
      <AutomationsNav />

      {planMissing && !trialRequired && <FlowsUpgradePanel />}

      {flows.isError ? (
        <Notice
          tone="error"
          title="Couldn't load flows"
          action={
            <Button variant="secondary" size="sm" onClick={() => void flows.refetch()}>
              Try again
            </Button>
          }
        >
          {errorMessage(flows.error)}
        </Notice>
      ) : planMissing && !flows.isPending && list.length === 0 ? null : (
        <>
          {list.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm text-muted">
                A customer is in at most one flow at a time. Flows are checked from top to bottom, before rules.
              </p>
              <Link to={`${base}/sessions`} className="text-sm text-accent-2 underline-offset-4 hover:underline">
                All sessions
              </Link>
            </div>
          )}
          <Table
            caption="Chatbot flows, in the order they are checked"
            columns={columns}
            rows={list}
            getRowId={(flow) => flow.id}
            loading={flows.isPending}
            empty={
              <EmptyState
                icon={<GitBranch className="size-5" aria-hidden="true" />}
                title="No flows yet"
                description={
                  <>
                    A rule answers one message with a fixed set of actions. A flow holds a conversation: it asks questions, saves the answers
                    and branches on what the customer picks.{' '}
                    <Link to={`/app/w/${workspaceId}/automations`} className="text-accent-2 underline underline-offset-4">
                      Go to rules
                    </Link>
                  </>
                }
                action={newFlow}
              />
            }
          />
        </>
      )}

      {!canManage && list.length > 0 && <Notice>You can view flows and their sessions. Only admins and owners can change them.</Notice>}

      <NewFlowDialog open={creating} onOpenChange={setCreating} flows={list} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null)
        }}
        title={`Delete “${deleting?.name ?? ''}”?`}
        description={
          deleting && deleting.live_sessions > 0
            ? `It stops straight away and ends ${deleting.live_sessions === 1 ? 'the conversation' : `${deleting.live_sessions} conversations`} in it now. Rules that start it will fail.`
            : 'It stops straight away and its versions and session log are removed. Rules that start it will fail.'
        }
        confirmLabel="Delete flow"
        danger
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </div>
  )
}
