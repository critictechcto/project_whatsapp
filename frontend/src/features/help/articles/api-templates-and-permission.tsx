// Guide: which templates the developer API can send, and asking people for permission (a page of the
// developer-api group). Backend: docs/contracts/developer-api.md ("Plans", "Consent and permission",
// "Asking people for permission"). Meta (checked 1 January 2027, hedged): the opt-in page
// (developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in) says the opt-in must
// clearly state that the person is opting in and name the business; the template categorization page
// (…/whatsapp/templates/template-categorization) says mixed utility and marketing content is marketing
// and that Meta can change a template's category.
import { site } from '../../../config/site'
import { Mono } from '../components/Code'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'

export default function ApiTemplatesAndPermission() {
  return (
    <>
      <GuideSection id="template-categories">
        <p>
          Tell your developer the template’s name as it appears on the Templates page, and its language when the name exists
          in more than one language. The values for <Mono>{'{{1}}'}</Mono>, <Mono>{'{{2}}'}</Mono>… go in the request, in
          order, as plain text.
        </p>
        <List>
          <li>
            <strong>Utility</strong> templates, such as an account confirmation or a welcome that only explains the account,
            work on every plan.
          </li>
          <li>
            <strong>Marketing</strong> templates need a plan with campaigns, and permission for offers from the person:{' '}
            <TextLink href="#permission">see below</TextLink>.
          </li>
          <li>Authentication (one-time code) templates can’t be sent with the API.</li>
          <li>
            Templates that need a header picture, video or document, a value in a website button, a copy-code button, or
            named variables such as <Mono>{'{{first_name}}'}</Mono> can’t be sent with the API yet: use numbered variables.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="category">
        <p>
          Under Meta’s current rules, a welcome message that also has an offer, a discount or a promotion is likely to be
          treated as marketing, and Meta can change a template’s category after approval, sometimes at once.
        </p>
        <p>
          {site.name} checks the category when your request arrives and again just before sending. If the template became
          marketing in between, the message isn’t sent unless your plan and the request allow marketing, and the{' '}
          <Ui>Activity</Ui> tab says why: <GuideLink slug="api-activity-and-limits" hash="results" />.
        </p>
      </GuideSection>

      <GuideSection id="permission">
        <p>
          Only message people who agreed. Meta’s current opt-in rules say the opt-in must clearly state that the person is
          agreeing to messages and must name your business. On your sign-up form, add a checkbox such as:
        </p>
        <blockquote className="border-l-4 border-line pl-4 text-ink">
          ☐ I agree to receive account updates from [your business name] on WhatsApp.
        </blockquote>
        <p>
          Your website sends <Mono>whatsapp_permission: true</Mono> only when it is ticked. Keep your own record of who
          ticked it and when: {site.name} keeps its record of each request for 90 days.
        </p>
        <p>For offers and promotions, add a separate box, never ticked in advance:</p>
        <blockquote className="border-l-4 border-line pl-4 text-ink">
          ☐ Send me offers and news from [your business name] on WhatsApp.
        </blockquote>
        <p>
          Your website sends <Mono>marketing_permission: true</Mono> only when this second box is ticked. {site.name} then
          records a marketing opt-in for the contact.
        </p>
        <p>
          Someone who opted out, for example by sending STOP, gets nothing, whatever your website sends: the API answers{' '}
          <Mono>contact_opted_out</Mono> (<GuideLink slug="api-error-codes" hash="status-409">error codes</GuideLink>).
        </p>
      </GuideSection>
    </>
  )
}
