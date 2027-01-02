import { Link } from 'react-router'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import type { Campaign } from '../api'
import { Notice } from '../components/Notice'
import { usePaymentIssue } from './api'
import { codeLabel } from './copy'
import { PaymentWarning } from './PaymentWarning'

/**
 * At the review step of a draft made by "Resend to failed contacts": what it resends, and a strong
 * warning while Meta's payment problem is still active.
 */
export function ResendNotice({ campaign }: { campaign: Campaign | undefined }) {
  const { workspaceId } = useWorkspace()
  const paymentIssue = usePaymentIssue()
  const source = campaign?.resent_from
  if (!campaign || !source) return null
  const contacts = campaign.audience.contact_ids?.length ?? 0
  const code = campaign.resend_error_code
  return (
    <div className="flex flex-col gap-3">
      {paymentIssue && <PaymentWarning />}
      <Notice title="This draft resends a campaign to its failed contacts">
        It goes to {formatNumber(contacts)} {contacts === 1 ? 'contact' : 'contacts'} who didn&apos;t get{' '}
        <Link to={`/app/w/${workspaceId}/campaigns/${source.id}`} className="font-medium text-ink underline underline-offset-2">
          {source.name}
        </Link>
        {code ? ` (${codeLabel(code).replace(/\.$/, '')})` : ''}, with the same template and values. Fix what made them fail before you
        launch, or they fail again.
      </Notice>
    </div>
  )
}
