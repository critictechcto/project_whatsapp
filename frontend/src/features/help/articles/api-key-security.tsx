// Guide: keep a developer API key safe, and what to do if one leaked (a page of the developer-api group).
// From the dashboard: developer/DeveloperKeysPage.tsx (Cancel key, Cancelled keys, Creator has left,
// Creator is no longer an admin) and developer/DeveloperActivityPage.tsx (Activity). Backend:
// docs/contracts/developer-api.md ("Keys", "Security" 3, 5 and 7, "Review fixes" → Creator demoted).
import { GuideLink, GuideSection, List, Problem, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function ApiKeySecurity() {
  return (
    <>
      <GuideSection id="key-safe">
        <List>
          <li>Keep the key in your server’s settings or secret store, not in your code repository.</li>
          <li>Send it only in the Authorization header, over HTTPS.</li>
          <li>Give each website or server its own key, so you can cancel one without stopping the others.</li>
          <li>
            Check the <Ui>Activity</Ui> tab now and then for IP addresses you don’t recognise:{' '}
            <GuideLink slug="api-activity-and-limits" hash="ip-addresses" />.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="key-leaked">
        <Steps label="If a key leaked">
          <Step title={<>Cancel it first: <Ui>Cancel key</Ui> on the API page</>} see="the key under Cancelled keys.">
            <p>
              It stops working at once, and messages it queued that haven’t gone out yet are not sent. If your website
              still needs to send, create a new key and put it on the website right after:{' '}
              <GuideLink slug="api-create-key" hash="create-key" />.
            </p>
          </Step>
          <Step title={<>Then check the <Ui>Activity</Ui> tab</>} see="what was sent with the key, and from which IP addresses.">
            <p>Look for messages you didn’t send and for IP addresses that aren’t your server’s.</p>
          </Step>
          <Step title="Find out how it leaked" see="the leak closed.">
            <p>
              For example a key committed to a code repository or pasted in a web page. Also check who is an owner or admin on
              the Team page.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="creator-left">
        <p>
          A key keeps working when the person who made it leaves, so your website doesn’t stop sending. The Keys tab marks
          it instead:
        </p>
        <Problem title="A key shows Creator has left">
          <p>The person who made it is no longer in your workspace and may still have the key.</p>
        </Problem>
        <Problem title="A key shows Creator is no longer an admin">
          <p>The person who made it is still in your workspace, but no longer an owner or admin, and may still have the key.</p>
        </Problem>
        <p>In both cases:</p>
        <List ordered>
          <li>
            Create a new key: <GuideLink slug="api-create-key" hash="create-key" />.
          </li>
          <li>Update the website.</li>
          <li>Then cancel this one.</li>
        </List>
      </GuideSection>
    </>
  )
}
