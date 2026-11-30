import { Megaphone } from 'lucide-react'
import { Link } from 'react-router'
import { useWorkspace } from '../../../../lib/workspace'

/** Replaces the campaigns report when the plan has analytics but not campaigns (409 `feature_not_available`, `campaigns`). */
export function CampaignsUpgradeNote() {
  const { workspaceId, can } = useWorkspace()
  return (
    <div role="status" className="flex items-start gap-3 rounded-xl border border-line bg-card px-4 py-3.5 text-sm">
      <Megaphone className="mt-0.5 size-4 shrink-0 text-accent-2" aria-hidden="true" />
      <div className="min-w-0">
        <p className="font-medium text-ink">Campaigns aren&apos;t included in your plan</p>
        <p className="mt-0.5 text-ink-2">
          Campaign reports show delivery, read and reply rates for each campaign you send.{' '}
          {can('admin') ? (
            <Link to={`/app/w/${workspaceId}/billing/plans`} className="font-medium text-accent-2 underline-offset-2 hover:underline">
              Compare plans
            </Link>
          ) : (
            'Ask a workspace owner or admin to change the plan.'
          )}
        </p>
      </div>
    </div>
  )
}
