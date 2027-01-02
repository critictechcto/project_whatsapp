// Guide: create a developer API key (a page of the developer-api group). From the dashboard:
// developer/DeveloperKeysPage.tsx (API page, Keys tab, Create key, "Your new key", I’ve saved the key,
// Cancel key). Backend: docs/contracts/developer-api.md ("Keys", "Security" 2 and 3). No real key shown.
import { API_KEY_VARIABLE } from '../../../config/developerApi'
import { site } from '../../../config/site'
import { Mono } from '../components/Code'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function ApiCreateKey() {
  return (
    <>
      <GuideSection id="create-key">
        <Steps label="Create an API key">
          <Step title={<>Open <Ui>API</Ui> under Workspace in {site.name}</>} see="the Keys tab.">
            <p>Only owners and admins see this page.</p>
          </Step>
          <Step title={<>Press <Ui>Create key</Ui> and name it</>} see="your new key, shown once.">
            <p>Name it after where it will run, such as Website.</p>
          </Step>
          <Step title="Copy it into your server’s settings" see="the key saved where only your server can read it.">
            <p>
              For example as an environment variable called <Mono>{API_KEY_VARIABLE}</Mono>. {site.name} shows the full key
              only this once; after you press <Ui>I’ve saved the key</Ui> nobody can see it again, not even us.
            </p>
          </Step>
        </Steps>
        <p>Every owner and admin gets an email when a key is created or cancelled.</p>
        <p>
          Keep the key on your server only: <GuideLink slug="api-key-security" hash="key-safe" />.
        </p>
      </GuideSection>

      <GuideSection id="replace-key">
        <p>You can have several keys at once, so you can replace one without a gap:</p>
        <List ordered>
          <li>Create a new key.</li>
          <li>Put it on your website.</li>
          <li>
            Then cancel the old one with <Ui>Cancel key</Ui> on the API page.
          </li>
        </List>
        <p>
          If the old key leaked, cancel it first instead:{' '}
          <GuideLink slug="api-key-security" hash="key-leaked">
            what to do if a key leaked
          </GuideLink>
          .
        </p>
      </GuideSection>
    </>
  )
}
