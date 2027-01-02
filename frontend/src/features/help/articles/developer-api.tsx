// Guide: the developer API, overview (the main page of the group; its other pages are api-*.tsx). From
// the dashboard: developer/DeveloperKeysPage.tsx and developer/DeveloperActivityPage.tsx. Backend:
// docs/contracts/developer-api.md ("Plans", "Public API"). Sections that used to be on this page moved
// to the group's pages (registry `moved`); GroupPages keeps their anchors in the page list.
import { site } from '../../../config/site'
import { GroupPages } from '../components/GroupPages'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'

export default function DeveloperApi() {
  return (
    <>
      <GuideSection id="before-you-start">
        <p>
          The {site.name} API lets your own website or app send one approved WhatsApp template to one person: for example a
          welcome message when someone signs up. You need:
        </p>
        <List>
          <li>
            A connected number: <GuideLink slug="connect-whatsapp-number" />.
          </li>
          <li>
            A paid trial or plan: <GuideLink slug="upchatz-trial-and-plans" />. When sending stops, the API stops too.
          </li>
          <li>
            An approved template, made on the Templates page:{' '}
            <GuideLink slug="api-templates-and-permission" hash="template-categories">which templates the API can send</GuideLink>.
          </li>
          <li>To be an owner or admin of the workspace, and someone who can change your website’s server code.</li>
        </List>
        <p>
          Every plan can use the API. Utility templates work on every plan; marketing templates need a plan with campaigns.
          The API doesn’t run campaigns, send chat replies, read your contacts or messages, or call your website back.
        </p>
      </GuideSection>

      <GuideSection id="how-it-works">
        <List ordered>
          <li>Someone signs up on your website and ticks the WhatsApp box.</li>
          <li>Your server sends one request to {site.name} with their number, the template and a reference (your own id for the
            message).</li>
          <li>
            {site.name} checks the key, your plan, the number and the permission, saves the contact, records the permission and
            queues the template. It answers that the message is accepted, or with an error that says why.
          </li>
          <li>
            Accepted means queued, not delivered. Whether WhatsApp delivered it shows on the API page under{' '}
            <Ui>Activity</Ui>, usually within seconds:{' '}
            <GuideLink slug="api-activity-and-limits" hash="results">see what happened</GuideLink>.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="pages">
        <p>
          Each page does one job. Start with the key and the template; give the pages on sending a message and on error
          codes to whoever changes your website’s code.
        </p>
        <GroupPages />
      </GuideSection>
    </>
  )
}
