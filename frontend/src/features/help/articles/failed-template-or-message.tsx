// Guide page: the 24-hour window, the template or the message. One of the failed-message guide's pages by cause (parent
// message-not-delivered); the dashboard links each code to its card here (failureCodes.ts `page`).
// The cards' text is in ../failedMessages.ts, rendered by FailureGroupSections.
import { FAILURE_GUIDE_SLUG } from '../../../components/app/whatsapp/failureCodes'
import { FailureGroupSections } from '../components/FailureCodeCards'
import { GuideLink } from '../components/prose'

export default function FailedTemplateOrMessage() {
  return (
    <>
      <p>
        Find the code shown under your message to see what it means, whether you can send it again and who can fix
        it. Another code, or how to send a message again? See{' '}
        <GuideLink slug={FAILURE_GUIDE_SLUG} hash="find-your-code">
          the list of all codes
        </GuideLink>
        .
      </p>
      <FailureGroupSections />
    </>
  )
}
