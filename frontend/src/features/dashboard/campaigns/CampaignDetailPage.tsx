import { useMutation, useQueryClient } from '@tanstack/react-query'
import { RotateCcw } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { api, unwrap } from '../../../api/client'
import { errorMessage, isApiError } from '../../../api/errors'
import { Button, buttonClasses, EmptyState, PageHeader, PageSpinner, StatusBadge, useToast } from '../../../components/app'
import { failureCodeInfo } from '../../../components/app/whatsapp/failureCodes'
import { site } from '../../../config/site'
import { formatDateTime, timeZoneName } from '../../../lib/datetime'
import { useWorkspace } from '../../../lib/workspace'
import { useSeenOnOpen } from '../alerts/api'
import { useEmailVerification } from '../auth/emailVerification'
import { FailureHelpLink } from '../help/FailureHelpLink'
import { EmailVerificationNotice } from '../auth/EmailVerificationNotice'
import { campaignKeys, storeCampaign, useCampaign, useCampaignProgress, type Campaign } from './api'
import { campaignError, type FriendlyError } from './campaignErrors'
import { CampaignFunnel } from './components/CampaignFunnel'
import { CampaignStatsGrid } from './components/CampaignStatsGrid'
import { ConfirmDialog } from './components/ConfirmDialog'
import { FailureReasons } from './components/FailureReasons'
import { Notice } from './components/Notice'
import { RecipientsTable } from './components/RecipientsTable'
import { formatNumber } from '../../../lib/format'
import { canResend, leftOutCopy, resendDroppedText } from './resend/copy'
import { ResendDialog } from './resend/ResendDialog'
import { actionCopy, allowedActions, isEditable, type CampaignAction } from './status'

function runAction(id: string, action: CampaignAction): Promise<Campaign> {
  const options = { params: { path: { id } } }
  if (action === 'pause') return unwrap(api.POST('/api/v1/campaigns/{id}/pause/', options))
  if (action === 'resume') return unwrap(api.POST('/api/v1/campaigns/{id}/resume/', options))
  return unwrap(api.POST('/api/v1/campaigns/{id}/cancel/', options))
}

const categoryLabels = { MARKETING: 'Marketing', UTILITY: 'Utility', AUTHENTICATION: 'Authentication' } as const

export function CampaignDetailPage() {
  const { id = '' } = useParams()
  const { workspaceId, timeZone, can } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const campaign = useCampaign(workspaceId, id)
  const [pending, setPending] = useState<CampaignAction | null>(null)
  const [alert, setAlert] = useState<FriendlyError | null>(null)
  const { blocked, handleRejection } = useEmailVerification()
  const noticeRef = useRef<HTMLDivElement>(null)
  const [failureCode, setFailureCode] = useState<string | null>(null)
  // "Resend to failed contacts": every failed contact (code null) or one reason's.
  const [resend, setResend] = useState<{ code: string | null } | null>(null)
  // Only resuming sends messages; pausing and cancelling always work.
  const resumeBlocked = pending === 'resume' && blocked
  const base = `/app/w/${workspaceId}/campaigns`

  useCampaignProgress(workspaceId)
  // Opening the page clears its "many messages failed" alert for this member.
  useSeenOnOpen(id)

  const transition = useMutation({
    mutationFn: (action: CampaignAction) => runAction(id, action),
    onSuccess: (updated, action) => {
      storeCampaign(queryClient, workspaceId, updated)
      void queryClient.invalidateQueries({ queryKey: campaignKeys.custom(workspaceId, 'recipients', id) })
      setPending(null)
      toast({ title: actionCopy[action].success })
    },
    onError: (error) => {
      // The dialog stays open and explains it.
      if (handleRejection(error)) return
      setPending(null)
      setAlert(campaignError(error))
      void queryClient.invalidateQueries({ queryKey: campaignKeys.detail(workspaceId, id) })
    },
  })

  if (campaign.isPending) return <PageSpinner />

  if (campaign.isError) {
    const missing = isApiError(campaign.error) && campaign.error.status === 404
    return (
      <EmptyState
        title={missing ? 'Campaign not found' : "Couldn't load this campaign"}
        description={missing ? 'It may have been deleted, or it belongs to another workspace.' : errorMessage(campaign.error)}
        action={
          <Link to={base} className={buttonClasses('secondary')}>
            Back to campaigns
          </Link>
        }
      />
    )
  }

  const data = campaign.data
  const actions = can('admin') ? allowedActions[data.status] : []
  const resendable = can('admin') && canResend(data.status, data.stats.failed)
  const copy = pending ? actionCopy[pending] : null
  const zone = timeZoneName(timeZone)
  const errorCode = (data.last_error_code && failureCodeInfo(data.last_error_code) ? data.last_error_code : null) ?? lastErrorCode(data.last_error)

  const schedule: { label: string; value: string }[] = [
    { label: 'Scheduled for', value: data.scheduled_at ? formatDateTime(data.scheduled_at, timeZone) : data.status === 'draft' ? 'Not set' : 'Sent on launch' },
    { label: 'Started', value: data.started_at ? formatDateTime(data.started_at, timeZone) : '—' },
    { label: data.status === 'cancelled' ? 'Cancelled' : 'Finished', value: data.completed_at ? formatDateTime(data.completed_at, timeZone) : '—' },
    { label: 'Created by', value: data.created_by.full_name || data.created_by.email },
  ]

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        eyebrow={
          <Link to={base} className="hover:text-ink">
            Campaigns
          </Link>
        }
        title={data.name}
        actions={
          (actions.length > 0 || resendable || (can('admin') && isEditable(data.status))) && (
            <>
              {can('admin') && isEditable(data.status) && (
                <Link to={`${base}/${data.id}/edit`} className={buttonClasses('secondary')}>
                  {data.status === 'draft' ? 'Continue editing' : 'Edit'}
                </Link>
              )}
              {actions.map((action) => (
                <Button
                  key={action}
                  variant={actionCopy[action].danger ? 'secondary' : 'primary'}
                  onClick={() => {
                    setAlert(null)
                    setPending(action)
                  }}
                >
                  {actionCopy[action].label}
                </Button>
              ))}
              {resendable && (
                <Button icon={<RotateCcw className="size-4" aria-hidden="true" />} onClick={() => setResend({ code: null })}>
                  Resend to failed contacts
                </Button>
              )}
            </>
          )
        }
      />

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-muted">
        <StatusBadge status={data.status} />
        <span>
          <span className="font-mono text-[13px] text-ink">{data.template.name}</span> · {categoryLabels[data.template.category]} template
        </span>
        <span>From {data.phone_number.display_phone_number}</span>
        {data.resent_from && (
          <span>
            Resend of{' '}
            <Link to={`${base}/${data.resent_from.id}`} className="font-medium text-ink underline underline-offset-2">
              {data.resent_from.name}
            </Link>
          </span>
        )}
      </div>

      {alert && (
        <Notice
          tone="error"
          action={
            alert.billing ? (
              <Link to={`/app/w/${workspaceId}/billing`} className={buttonClasses('secondary', 'sm')}>
                View plans
              </Link>
            ) : undefined
          }
        >
          {alert.message}
        </Notice>
      )}

      {data.last_error && (data.status === 'paused' || data.status === 'failed' || errorCode) && (
        <Notice tone="warning" title={noticeTitle(data.status, errorCode)}>
          {data.last_error}
          {data.status === 'paused' && errorCode && isRestriction(errorCode) && (
            <span className="mt-1 block">
              {can('admin')
                ? `${site.name} sends nothing new until you resume. A few messages already on their way may still go out. Customers already tried are not sent again.`
                : `${site.name} sends nothing new until an admin resumes it. A few messages already on their way may still go out.`}
            </span>
          )}
          {errorCode && (
            <span className="mt-1 block">
              <FailureHelpLink code={errorCode} reason={data.last_error} />
            </span>
          )}
        </Notice>
      )}

      {data.resend_dropped && data.resend_dropped.total > 0 && (
        <Notice title={resendDroppedText(data.resend_dropped.total)}>
          {data.resend_dropped.reasons.map((row) => `${leftOutCopy[row.reason].label} (${formatNumber(row.count)})`).join(' · ')}
          {data.status === 'cancelled' && data.stats.total === 0 && (
            <span className="mt-1 block">Nobody was left to send it to when it was due, so {site.name} cancelled it without sending anything.</span>
          )}
        </Notice>
      )}
      {data.status === 'draft' && (
        <Notice title="Not launched yet">This draft hasn't sent anything. Finish the steps and confirm consent to launch it.</Notice>
      )}
      {data.status === 'scheduled' && data.scheduled_at && (
        <Notice title="Scheduled">
          Sending starts {formatDateTime(data.scheduled_at, timeZone)} ({zone}). You can edit or cancel it until then.
        </Notice>
      )}

      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 rounded-xl border border-line bg-card px-5 py-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
        {schedule.map((item) => (
          <div key={item.label}>
            <dt className="text-[12px] text-muted">{item.label}</dt>
            <dd className="text-ink">{item.value}</dd>
          </div>
        ))}
      </dl>
      <p className="-mt-4 text-[12px] text-muted">Times are shown in {zone}.</p>

      <CampaignStatsGrid stats={data.stats} />
      <CampaignFunnel stats={data.stats} />
      <FailureReasons
        campaignId={data.id}
        failed={data.stats.failed}
        selectedCode={failureCode}
        onSelectCode={setFailureCode}
        onResend={resendable ? (code) => setResend({ code }) : undefined}
      />
      <RecipientsTable campaignId={data.id} campaignStatus={data.status} errorCode={failureCode} onErrorCodeChange={setFailureCode} />

      {resend && (
        <ResendDialog
          key={resend.code ?? ''}
          campaign={data}
          errorCode={resend.code}
          open
          onOpenChange={(open) => {
            if (!open) setResend(null)
          }}
        />
      )}

      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open && !transition.isPending) setPending(null)
        }}
        title={copy?.title ?? ''}
        description={copy?.description}
        confirmLabel={copy?.confirm ?? ''}
        danger={copy?.danger}
        loading={transition.isPending}
        confirmDisabled={resumeBlocked}
        initialFocus={resumeBlocked ? noticeRef : undefined}
        onConfirm={() => {
          if (pending && !resumeBlocked) transition.mutate(pending)
        }}
      >
        {pending === 'resume' && <EmailVerificationNotice ref={noticeRef} action="resume this campaign" />}
      </ConfirmDialog>
    </div>
  )
}

/** A Meta code named in a campaign's last error ("… (error 131049) …"), when the shared list knows it. */
function lastErrorCode(text: string): string | null {
  const code = /\b(1\d{5}|368)\b/.exec(text)?.[1]
  return code && failureCodeInfo(code) ? code : null
}

/** Meta codes that pause campaigns on the number or account (docs/contracts/messaging-limits.md): restrictions,
 * payment, registration (133010, 131045), a test number's display name (131037) and maintenance (131057). */
const RESTRICTION_CODES = new Set(['131048', '131064', '131031', '368', '131042', '133010', '131045', '131037', '131057'])

function isRestriction(code: string) {
  return RESTRICTION_CODES.has(code)
}

function noticeTitle(status: Campaign['status'], code: string | null): string {
  if (status === 'paused') return code && isRestriction(code) ? 'Paused because of a problem Meta reported' : 'Sending paused'
  if (status === 'failed') return 'Campaign stopped'
  return code && isRestriction(code) ? 'Meta stopped some messages' : 'Meta held back some messages'
}
