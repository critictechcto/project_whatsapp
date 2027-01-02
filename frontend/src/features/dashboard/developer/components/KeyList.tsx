import { useQueryClient } from '@tanstack/react-query'
import { KeyRound, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Button, Dialog, EmptyState, Skeleton, StatusBadge, useToast } from '../../../../components/app'
import { formatDateTime, formatRelative } from '../../../../lib/datetime'
import { useWorkspace } from '../../../../lib/workspace'
import { actionErrorMessage } from '../../settings/ui/hooks'
import { HelpLink } from '../../help/HelpLink'
import { cancelApiKey, developerKeys, useApiKeys } from '../queries'
import { API_GUIDE_PAGES } from './DeveloperFrame'
import type { ApiKey } from '../types'

export const CREATOR_LEFT_WARNING =
  'This person may still have the key. Create a new key, update the website, then cancel this one.'

export function KeyList({ onCreate }: { onCreate: () => void }) {
  const keys = useApiKeys()
  const [cancelling, setCancelling] = useState<ApiKey | null>(null)

  if (keys.isPending) {
    return (
      <div className="flex flex-col gap-3" aria-busy="true">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
    )
  }
  if (keys.isError) {
    return <p className="rounded-xl border border-line bg-card px-4 py-6 text-sm text-muted">{actionErrorMessage(keys.error)}</p>
  }
  const active = keys.data.filter((key) => key.status === 'active')
  const cancelled = keys.data.filter((key) => key.status === 'cancelled')
  if (keys.data.length === 0) {
    return (
      <EmptyState
        icon={<KeyRound className="size-5" aria-hidden="true" />}
        title="No API keys yet"
        description="Create a key, then put it in your website's server settings to send WhatsApp messages from your own code."
        action={<Button onClick={onCreate}>Create a key</Button>}
      />
    )
  }

  return (
    <div className="flex flex-col gap-3">
      <ul aria-label="Active keys" className="flex flex-col gap-3">
        {active.map((key) => (
          <KeyCard key={key.id} apiKey={key} onCancel={() => setCancelling(key)} />
        ))}
      </ul>
      {active.length === 0 && <p className="text-sm text-muted">No active keys. Create one to send with the API.</p>}
      {cancelled.length > 0 && (
        <details className="group rounded-xl border border-line bg-card">
          <summary className="touch-target flex cursor-pointer items-center px-4 py-3 text-sm font-medium text-ink">
            Cancelled keys ({cancelled.length})
          </summary>
          <ul aria-label="Cancelled keys" className="flex flex-col gap-3 border-t border-line-2 p-3">
            {cancelled.map((key) => (
              <KeyCard key={key.id} apiKey={key} />
            ))}
          </ul>
        </details>
      )}
      <CancelKeyDialog apiKey={cancelling} onClose={() => setCancelling(null)} />
    </div>
  )
}

function KeyCard({ apiKey, onCancel }: { apiKey: ApiKey; onCancel?: () => void }) {
  const { timeZone } = useWorkspace()
  const isActive = apiKey.status === 'active'
  // The creator left, or was demoted below admin: they may still have the key.
  const creatorLeft = isActive && !apiKey.created_by_is_member
  const creatorDemoted = isActive && apiKey.created_by_is_member && !apiKey.created_by_is_admin
  const creatorWarning = creatorLeft || creatorDemoted
  return (
    <li className="rounded-xl border border-line bg-card px-4 py-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-medium text-ink">{apiKey.name}</h3>
            <StatusBadge tone={isActive ? 'green' : 'neutral'}>{isActive ? 'Active' : 'Cancelled'}</StatusBadge>
            {creatorLeft && <StatusBadge tone="amber">Creator has left</StatusBadge>}
            {creatorDemoted && <StatusBadge tone="amber">Creator is no longer an admin</StatusBadge>}
          </div>
          <p className="mt-1 font-mono text-[13px] text-muted">{apiKey.prefix}…</p>
          <dl className="mt-2 grid gap-x-6 gap-y-1 text-[13px] sm:grid-cols-2">
            <div className="flex gap-1.5">
              <dt className="text-muted">Created</dt>
              <dd className="text-ink">
                {formatDateTime(apiKey.created_at, timeZone)}
                {apiKey.created_by_name ? ` by ${apiKey.created_by_name}` : ''}
              </dd>
            </div>
            <div className="flex flex-wrap gap-x-1.5">
              <dt className="text-muted">Last used</dt>
              <dd className="text-ink">
                {apiKey.last_used_at ? (
                  <>
                    <time dateTime={apiKey.last_used_at} title={formatDateTime(apiKey.last_used_at, timeZone)}>
                      {formatRelative(apiKey.last_used_at)}
                    </time>
                    {apiKey.last_used_ip && (
                      <>
                        {' from '}
                        <span className="font-mono">{apiKey.last_used_ip}</span>
                      </>
                    )}
                  </>
                ) : (
                  'Never'
                )}
              </dd>
            </div>
            {apiKey.cancelled_at && (
              <div className="flex gap-1.5 sm:col-span-2">
                <dt className="text-muted">Cancelled</dt>
                <dd className="text-ink">
                  {formatDateTime(apiKey.cancelled_at, timeZone)}
                  {apiKey.cancelled_by_name ? ` by ${apiKey.cancelled_by_name}` : ''}
                </dd>
              </div>
            )}
          </dl>
        </div>
        {isActive && onCancel && (
          <Button variant="secondary" onClick={onCancel} aria-label={`Cancel the key ${apiKey.name}`}>
            Cancel key
          </Button>
        )}
      </div>
      {creatorWarning && (
        <p role="note" className="mt-3 flex items-start gap-2 rounded-lg bg-amber-soft px-3 py-2 text-[13px] text-ink">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-amber" aria-hidden="true" />
          <span>
            {CREATOR_LEFT_WARNING}{' '}
            <HelpLink slug={API_GUIDE_PAGES.security} hash="creator-left">
              Keep your API key safe
            </HelpLink>
          </span>
        </p>
      )}
    </li>
  )
}

function CancelKeyDialog({ apiKey, onClose }: { apiKey: ApiKey | null; onClose: () => void }) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [busy, setBusy] = useState(false)

  const confirm = async () => {
    if (!apiKey) return
    setBusy(true)
    try {
      await cancelApiKey(apiKey.id)
      await queryClient.invalidateQueries({ queryKey: developerKeys.custom(workspaceId, 'keys') })
      toast({ title: `Key "${apiKey.name}" cancelled`, description: 'Requests with it are refused from now on.', tone: 'success' })
      onClose()
    } catch (error) {
      toast({ title: "Couldn't cancel the key", description: actionErrorMessage(error), tone: 'error' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={apiKey !== null}
      onOpenChange={(open) => !open && !busy && onClose()}
      dismissible={!busy}
      title={apiKey ? `Cancel the key "${apiKey.name}"?` : ''}
      description="It stops working at once, and messages it queued that haven't gone out yet are not sent. This can't be undone."
      footer={
        <>
          <Button variant="secondary" disabled={busy} onClick={onClose}>
            Keep the key
          </Button>
          <Button variant="danger" loading={busy} onClick={() => void confirm()}>
            Cancel key
          </Button>
        </>
      }
    />
  )
}
