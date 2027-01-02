// Guide: the developer API's Activity tab, IP addresses and limits (a page of the developer-api group).
// From the dashboard: developer/DeveloperActivityPage.tsx (Activity, New IP address) and
// developer/DeveloperKeysPage.tsx (Daily limit, last used). Backend: docs/contracts/developer-api.md
// ("Rate limits", "Security" 1, "Request log").
import { Mono } from '../components/Code'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'

export default function ApiActivityAndLimits() {
  return (
    <>
      <GuideSection id="results">
        <p>
          The <Ui>Activity</Ui> tab on the API page lists every request made with your keys in the last 90 days: sent or
          refused and why, the template, a masked phone number, the key and the request id.
        </p>
        <p>
          Failed messages link to <GuideLink slug="message-not-delivered" />. A refused request’s code is explained in{' '}
          <GuideLink slug="api-error-codes" />.
        </p>
      </GuideSection>

      <GuideSection id="ip-addresses">
        <p>
          Each row shows the IP address the request came from, usually your website’s server, and marks a{' '}
          <Ui>New IP address</Ui> the first time a key is used from it. The Keys tab shows when and from which IP each key
          was last used.
        </p>
        <p>
          Check the Activity tab now and then for IP addresses you don’t recognise:{' '}
          <GuideLink slug="api-key-security" hash="key-safe" />.
        </p>
      </GuideSection>

      <GuideSection id="limits">
        <List>
          <li>60 requests a minute per key, and 120 a minute for all your keys together.</li>
          <li>
            A daily limit on accepted messages in any 24 hours, 1,000 unless an owner or admin changes it on the API page (up
            to 10,000). It limits the damage if a key leaks.
          </li>
          <li>
            Meta’s own messaging limit still applies: <GuideLink slug="messaging-limit" />.
          </li>
        </List>
        <p>
          Over a limit you get <Mono>429</Mono> with a <Mono>Retry-After</Mono> header: wait that many seconds before trying
          again (<GuideLink slug="api-error-codes" hash="status-429">429 error codes</GuideLink>).
        </p>
      </GuideSection>
    </>
  )
}
