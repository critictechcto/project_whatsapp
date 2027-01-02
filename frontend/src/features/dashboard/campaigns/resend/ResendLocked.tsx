import { Link } from 'react-router'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import type { Campaign } from '../api'
import { Notice } from '../components/Notice'

type Source = NonNullable<Campaign['resent_from']>

/** A resend draft's audience and template are fixed (the API refuses changes: `resend_draft_locked`). */
export function ResendLockedNote({ source }: { source: Source }) {
  const { workspaceId } = useWorkspace()
  return (
    <Notice title="Fixed for this resend">
      This resend goes to the contacts chosen from{' '}
      <Link to={`/app/w/${workspaceId}/campaigns/${source.id}`} className="font-medium text-ink underline underline-offset-2">
        {source.name}
      </Link>
      , with its template. To send to other contacts or with another template, make a new campaign.
    </Notice>
  )
}

/** The Audience step of a resend draft: who it goes to, not editable. */
export function ResendAudience({ campaign }: { campaign: Campaign }) {
  const count = campaign.audience.contact_ids?.length ?? 0
  return (
    <div className="flex max-w-2xl flex-col gap-4">
      {campaign.resent_from && <ResendLockedNote source={campaign.resent_from} />}
      <p className="text-sm text-ink">
        {formatNumber(count)} chosen {count === 1 ? 'contact' : 'contacts'} who didn&apos;t get it. UpChatz checks them again when you
        launch and leaves out anyone who got it in the meantime.
      </p>
    </div>
  )
}
