import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { errorMessage } from '../../../../../api/errors'
import { Button, Drawer, Spinner, StatusBadge, useToast } from '../../../../../components/app'
import { formatDateTime } from '../../../../../lib/datetime'
import { cn } from '../../../../../lib/cn'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { formatPhone } from '../../../contacts/lib/phone'
import { flowKeys, flowRequests, flowSessionKeys, LIVE_SESSION_STATUSES, useFlowSession, type FlowSessionDetail } from '../api'
import { nodeTypeLabels, sessionSourceLabels, sessionStatusInfo, stepStatusInfo } from '../labels'

const stepDot: Record<string, string> = {
  green: 'bg-accent',
  blue: 'bg-[#2f7fc1]',
  neutral: 'bg-muted/60',
  red: 'bg-signal',
  amber: 'bg-amber',
}

/** A session's details and steps as a timeline, with End session for admins. */
export function FlowSessionDrawer({ sessionId, onClose }: { sessionId: string | null; onClose: () => void }) {
  const { workspaceId } = useWorkspace()
  const session = useFlowSession(workspaceId, sessionId ?? undefined)
  const data = session.data

  return (
    <Drawer
      open={sessionId !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      width="max-w-lg"
      title={data ? data.contact.name || formatPhone(data.contact.phone_e164) : 'Session'}
      description={data ? `${data.flow.name} · version ${data.version_number}` : undefined}
    >
      {session.isPending ? (
        <div className="grid place-items-center py-12">
          <Spinner label="Loading the session" />
        </div>
      ) : session.isError ? (
        <Notice tone="error" title="Couldn't load this session">
          {errorMessage(session.error)}
        </Notice>
      ) : data ? (
        <SessionDetail session={data} />
      ) : null}
    </Drawer>
  )
}

function SessionDetail({ session }: { session: FlowSessionDetail }) {
  const { workspaceId, timeZone, can } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [confirming, setConfirming] = useState(false)
  const live = LIVE_SESSION_STATUSES.includes(session.status)
  const status = sessionStatusInfo[session.status]
  const variables = Object.entries(session.variables ?? {})

  const end = useMutation({
    mutationFn: () => flowRequests.endSession(session.id),
    onSuccess: (saved) => {
      queryClient.setQueryData(flowSessionKeys.detail(workspaceId, saved.id), saved)
      setConfirming(false)
      toast({ title: 'Session ended' })
    },
    onError: (error) => {
      setConfirming(false)
      toast({ title: "Couldn't end the session", description: errorMessage(error) })
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: flowSessionKeys.lists(workspaceId) })
      void queryClient.invalidateQueries({ queryKey: flowKeys.lists(workspaceId) })
    },
  })

  return (
    <div className="flex flex-col gap-5">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
        <div>
          <dt className="text-[12px] text-muted">Status</dt>
          <dd className="mt-0.5">
            <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
          </dd>
        </div>
        <div>
          <dt className="text-[12px] text-muted">Source</dt>
          <dd className="mt-0.5 text-ink">{sessionSourceLabels[session.source]}</dd>
        </div>
        <div>
          <dt className="text-[12px] text-muted">Phone</dt>
          <dd className="mt-0.5 font-mono text-[13px] text-ink">{formatPhone(session.contact.phone_e164)}</dd>
        </div>
        <div>
          <dt className="text-[12px] text-muted">Current step</dt>
          <dd className="mt-0.5 font-mono text-[13px] text-ink">{session.current_node_id || '—'}</dd>
        </div>
        <div>
          <dt className="text-[12px] text-muted">Started</dt>
          <dd className="mt-0.5 text-ink">{formatDateTime(session.created_at, timeZone)}</dd>
        </div>
        <div>
          <dt className="text-[12px] text-muted">{live ? 'Ends if idle at' : 'Ended'}</dt>
          <dd className="mt-0.5 text-ink">{formatDateTime(live ? session.expires_at : session.ended_at, timeZone)}</dd>
        </div>
      </dl>

      <div className="flex flex-wrap gap-2">
        <Link
          to={`/app/w/${workspaceId}/inbox/${session.conversation_id}`}
          className="touch-target inline-flex h-10 items-center text-sm text-accent-2 underline-offset-4 hover:underline"
        >
          Open conversation
        </Link>
        {live && can('admin') && !confirming && (
          <Button variant="secondary" className="ml-auto" onClick={() => setConfirming(true)}>
            End session
          </Button>
        )}
      </div>

      {live && confirming && (
        <Notice
          tone="warning"
          title="End this session?"
          action={
            <div className="flex flex-wrap gap-2">
              <Button variant="danger" size="sm" loading={end.isPending} onClick={() => end.mutate()}>
                Yes, end session
              </Button>
              <Button variant="secondary" size="sm" disabled={end.isPending} onClick={() => setConfirming(false)}>
                Keep it running
              </Button>
            </div>
          }
        >
          The flow stops for this customer now. Nothing more is sent, and their next message goes to your flows and rules as usual.
        </Notice>
      )}

      {variables.length > 0 && (
        <section aria-labelledby="session-variables">
          <h3 id="session-variables" className="font-mono text-[12px] uppercase tracking-[0.12em] text-muted">
            Saved answers
          </h3>
          <dl className="mt-2 divide-y divide-line-2 rounded-lg border border-line text-sm">
            {variables.map(([key, value]) => (
              <div key={key} className="flex justify-between gap-3 px-3 py-2">
                <dt className="font-mono text-[12px] text-muted">{key}</dt>
                <dd className="min-w-0 truncate text-ink">{String(value ?? '')}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <section aria-labelledby="session-steps">
        <h3 id="session-steps" className="font-mono text-[12px] uppercase tracking-[0.12em] text-muted">
          Steps
        </h3>
        {session.steps.length === 0 ? (
          <p className="mt-2 text-sm text-muted">No steps yet.</p>
        ) : (
          <ol aria-label="Steps" className="mt-3 flex flex-col">
            {session.steps.map((step, index) => {
              const info = stepStatusInfo[step.status]
              const last = index === session.steps.length - 1
              return (
                <li key={step.id} className="relative flex gap-3 pb-4 last:pb-0">
                  {!last && <span aria-hidden="true" className="absolute left-[5px] top-4 h-full w-px bg-line" />}
                  <span aria-hidden="true" className={cn('relative mt-1.5 size-[11px] shrink-0 rounded-full ring-2 ring-card', stepDot[info.tone])} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="font-medium text-ink">{nodeTypeLabels[step.node_type]}</span>
                      <span className="font-mono text-[12px] text-muted">{step.node_id}</span>
                      {step.status !== 'succeeded' && <StatusBadge tone={info.tone}>{info.label}</StatusBadge>}
                    </div>
                    {step.detail && <p className="mt-0.5 text-[13px] text-ink-2">{step.detail}</p>}
                    <p className="mt-0.5 text-[12px] text-muted">{formatDateTime(step.created_at, timeZone)}</p>
                  </div>
                </li>
              )
            })}
          </ol>
        )}
      </section>
    </div>
  )
}
