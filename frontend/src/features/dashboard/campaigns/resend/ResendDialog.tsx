import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { errorMessage, isApiError } from '../../../../api/errors'
import { Button, Dialog, Skeleton, useToast } from '../../../../components/app'
import { isUpchatzCode } from '../../../../components/app/whatsapp/failureCodes'
import { formatDateTime } from '../../../../lib/datetime'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import { FailureHelpLink } from '../../help/FailureHelpLink'
import { campaignKeys, storeCampaign, type Campaign } from '../api'
import { campaignError } from '../campaignErrors'
import { Notice } from '../components/Notice'
import { createResend, usePaymentIssue, useResendPreview } from './api'
import { codeLabel, fixCopy, groupLeftOut, leftOutCopy, type ResendIncluded } from './copy'
import { PaymentWarning } from './PaymentWarning'

type ResendDialogProps = {
  campaign: Campaign
  /** One failure code from "Why messages failed", or null for every failed contact. */
  errorCode: string | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

function plural(count: number, one: string, many: string) {
  return `${formatNumber(count)} ${count === 1 ? one : many}`
}

/**
 * "Resend to failed contacts": shows who the new draft would include and who is left out, and why,
 * then makes the draft and opens its review step. Nothing is sent from here.
 */
export function ResendDialog({ campaign, errorCode, open, onOpenChange }: ResendDialogProps) {
  const { workspaceId, timeZone } = useWorkspace()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const preview = useResendPreview(campaign.id, errorCode, open)
  const paymentIssue = usePaymentIssue()
  const base = `/app/w/${workspaceId}/campaigns`

  const create = useMutation({
    mutationFn: () => createResend(campaign.id, errorCode),
    onSuccess: (draft) => {
      storeCampaign(queryClient, workspaceId, draft)
      void queryClient.invalidateQueries({ queryKey: campaignKeys.lists(workspaceId) })
      // Every campaign's failure reasons and resend previews count the family's open drafts.
      void queryClient.invalidateQueries({ queryKey: campaignKeys.custom(workspaceId, 'recipients') })
      onOpenChange(false)
      navigate(`${base}/${draft.id}/edit?step=review`)
      toast({ title: 'Draft ready to review', description: 'Nothing is sent until you launch it.' })
    },
    onError: () => {
      void preview.refetch()
    },
  })

  const data = preview.data
  const existing = data?.existing_draft_id ?? null
  const groups = data ? groupLeftOut(data.leave_out) : []
  const createError = create.error ? (isApiError(create.error, 'nothing_to_resend') ? create.error.message : campaignError(create.error).message) : null

  return (
    <Dialog
      size="lg"
      open={open}
      onOpenChange={(next) => {
        if (!create.isPending) onOpenChange(next)
      }}
      dismissible={!create.isPending}
      title={errorCode ? 'Resend to these failed contacts' : 'Resend to failed contacts'}
      description={
        errorCode
          ? `Only the contacts that failed with “${codeLabel(errorCode).replace(/\.$/, '')}”. A new draft is made with the same template, values and number.`
          : 'A new draft is made with the same template, values and number. This campaign and its results stay as they are.'
      }
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={create.isPending}>
            Go back
          </Button>
          <Button
            loading={create.isPending}
            disabled={!data || (!existing && (data.number_disconnected || data.included === 0))}
            onClick={() => create.mutate()}
          >
            {existing ? 'Open the draft' : data ? `Make a draft for ${plural(data.included, 'contact', 'contacts')}` : 'Make the draft'}
          </Button>
        </>
      }
    >
      {preview.isError ? (
        <Notice tone="error" title="Couldn't count the failed contacts">
          {errorMessage(preview.error)}
        </Notice>
      ) : !data ? (
        <div className="flex flex-col gap-3" aria-busy="true" aria-label="Counting the failed contacts">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {createError && <Notice tone="error">{createError}</Notice>}
          {data.number_disconnected && (
            <Notice tone="error" title="This campaign's number is no longer connected">
              Connect this number again on the WhatsApp page, or start a new campaign. A resend always goes from the campaign&apos;s own
              number.
            </Notice>
          )}
          {paymentIssue && <PaymentWarning />}

          <div className="grid grid-cols-2 gap-3" role="group" aria-label="Who the draft includes">
            <Count value={data.included} label="in the new draft" />
            <Count value={data.left_out} label="left out" />
          </div>
          <p className="text-[13px] text-muted">
            Nothing is sent yet. You review the draft and launch it yourself; the launch checks consent, your plan, the template and your
            sending limit again.
          </p>

          {existing && (
            <Notice title="You already made this draft">
              It hasn&apos;t been launched yet, so it opens instead of a second one. That way nobody gets the campaign twice.
            </Notice>
          )}
          {data.template_problem && (
            <Notice tone="warning" title="Fix the template first">
              {data.template_problem}
            </Notice>
          )}
          {data.header_file_missing && (
            <Notice tone="warning" title="Upload the header file again">
              The campaign&apos;s header file was deleted. Upload it in the draft&apos;s Personalise step before you launch.
            </Notice>
          )}

          {data.include.length > 0 && (
            <section aria-labelledby="resend-included-heading">
              <h3 id="resend-included-heading" className="text-sm font-medium text-ink">
                Included
              </h3>
              <ul className="mt-1.5 flex flex-col divide-y divide-line-2 rounded-lg border border-line">
                {data.include.map((row) => (
                  <IncludedRow key={row.error_code} row={row} />
                ))}
              </ul>
            </section>
          )}

          {groups.length > 0 && (
            <section aria-labelledby="resend-left-out-heading">
              <h3 id="resend-left-out-heading" className="text-sm font-medium text-ink">
                Left out
              </h3>
              <ul className="mt-1.5 flex flex-col divide-y divide-line-2 rounded-lg border border-line">
                {groups.map((group) => (
                  <li key={group.reason} className="flex gap-3 px-3.5 py-3">
                    <p className="w-10 shrink-0 font-mono text-sm tabular-nums text-ink">{formatNumber(group.count)}</p>
                    <div className="min-w-0 flex-1 text-[13px] leading-5">
                      <p className="font-medium text-ink">{leftOutCopy[group.reason].label}</p>
                      <p className="text-ink-2">{leftOutCopy[group.reason].detail}</p>
                      {group.reason === 'wait_24_hours' && group.availableAt && (
                        <p className="mt-0.5 text-muted">You can resend to them from {formatDateTime(group.availableAt, timeZone)}.</p>
                      )}
                      {group.rows.some((row) => row.error_code) && (
                        <p className="mt-0.5 text-[12px] text-muted">
                          {group.rows
                            .filter((row) => row.error_code)
                            .map((row) => `${codeLabel(row.error_code).replace(/\.$/, '')} (${formatNumber(row.count)})`)
                            .join(' · ')}
                        </p>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </Dialog>
  )
}

function Count({ value, label }: { value: number; label: string }) {
  return (
    <div className="rounded-lg border border-line bg-paper-2/50 px-3.5 py-3">
      <p className="font-display text-2xl font-semibold tabular-nums tracking-[-0.02em] text-ink">{formatNumber(value)}</p>
      <p className="text-[13px] text-muted">{label}</p>
    </div>
  )
}

function IncludedRow({ row }: { row: ResendIncluded }) {
  const label = codeLabel(row.error_code)
  const fix = row.fix ? fixCopy[row.fix] : null
  return (
    <li className="flex gap-3 px-3.5 py-3">
      <p className="w-10 shrink-0 font-mono text-sm tabular-nums text-ink">{formatNumber(row.count)}</p>
      <div className="min-w-0 flex-1 text-[13px] leading-5">
        <p className="font-medium text-ink">
          {label}
          {row.error_code && !isUpchatzCode(row.error_code) && <span className="ml-1.5 font-mono text-[12px] font-normal text-muted">{row.error_code}</span>}
        </p>
        {fix && (
          <p className="mt-0.5 text-amber">
            <span className="font-medium">Fix this first:</span> {fix}
          </p>
        )}
        {fix && <FailureHelpLink code={row.error_code} reason={label} />}
      </div>
    </li>
  )
}
