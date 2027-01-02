// Guide page: messages UpChatz stopped before WhatsApp. One of the failed-message guide's pages by cause (parent
// message-not-delivered); the dashboard links each code to its card here (failureCodes.ts `page`).
// The cards' text is in ../failedMessages.ts, rendered by FailureGroupSections.
import { FAILURE_GUIDE_SLUG } from '../../../components/app/whatsapp/failureCodes'
import { FailureGroupSections } from '../components/FailureCodeCards'
import { GuideLink } from '../components/prose'

export default function FailedStoppedByUpchatz() {
  return (
    <>
      <p>
        Find the reason shown under your message to see what it means, whether you can send it again and who can fix
        it. Another reason, or how to send a message again? See{' '}
        <GuideLink slug={FAILURE_GUIDE_SLUG} hash="find-your-code">
          the list of all codes
        </GuideLink>
        .
      </p>
      <FailureGroupSections />
    </>
  )
}
