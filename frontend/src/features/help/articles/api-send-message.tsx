// Guide: send a message with the developer API (a page of the developer-api group). Backend:
// docs/contracts/developer-api.md ("Public API", "Request log" → request id, "Security" 4, 5 and 8).
// Every sample comes from config/developerApi.ts, which a test checks against backend/openapi.yml.
// Examples use fake numbers and no real key.
import { DEVELOPER_API_URL, sampleAccepted, sampleCurl, sampleNode, samplePhp, samplePython } from '../../../config/developerApi'
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { Code, Mono } from '../components/Code'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'

const curl = sampleCurl()
const node = sampleNode()
const php = samplePhp()
const python = samplePython()

const accepted = JSON.stringify(sampleAccepted, null, 2)

export default function ApiSendMessage() {
  return (
    <>
      <GuideSection id="send">
        <Callout tone="warning" title="From your server only">
          <p>
            Call the API from your server, never from a web page, a browser or a phone app: anyone can read a key there. The
            API refuses browser calls, and a key in a URL or in the body is refused too.
          </p>
        </Callout>
        <p>
          Send a <Mono>POST</Mono> to <Mono>{DEVELOPER_API_URL}</Mono> with the key in the <Mono>Authorization</Mono> header
          and a JSON body. The phone number must include the country code, like <Mono>+919876543210</Mono>: {site.name} never
          guesses it. The name is used only when the contact has no name yet, and never replaces a name you
          already have.
        </p>
        <Code label="cURL">{curl}</Code>
        <Code label="Node.js">{node}</Code>
        <Code label="PHP">{php}</Code>
        <Code label="Python">{python}</Code>
        <p>
          Put the values for the template’s <Mono>{'{{1}}'}</Mono>, <Mono>{'{{2}}'}</Mono>… in <Mono>values</Mono>, in
          order, as plain text, and add <Mono>language</Mono> when the template’s name exists in more than one language. Send{' '}
          <Mono>whatsapp_permission: true</Mono> only when the person ticked the WhatsApp box, and{' '}
          <Mono>marketing_permission: true</Mono> only when they ticked the box for offers:{' '}
          <GuideLink slug="api-templates-and-permission" />.
        </p>
        <p>
          The other fields: <Mono>from_number</Mono> (one of your WhatsApp numbers in the same form, when you have more than
          one; otherwise your default number is used). Nothing else is accepted, and the body can be at most 16 KB.
        </p>
      </GuideSection>

      <GuideSection id="response">
        <p>
          An accepted request gets <Mono>202</Mono> with <Mono>“status”: “accepted”</Mono>:
        </p>
        <Code label="The answer when it is accepted (202)">{accepted}</Code>
        <p>
          Accepted means queued, not delivered. Whether WhatsApp delivered it shows on the API page under <Ui>Activity</Ui>,
          usually within seconds: <GuideLink slug="api-activity-and-limits" hash="results" />.
        </p>
        <p>
          A refused request gets an error that says why: <GuideLink slug="api-error-codes" />.
        </p>
        <p>
          Every answer has an <Mono>X-Request-Id</Mono> header. Errors also carry it in{' '}
          <Mono>error.details.request_id</Mono>. Quote it when you ask us for help.
        </p>
      </GuideSection>

      <GuideSection id="reference">
        <p>
          The <Mono>reference</Mono> is your own id for the message, such as <Mono>signup-</Mono> and your user’s id. Use
          letters, digits and <Mono>. _ - :</Mono>, up to 100 characters.
        </p>
        <List>
          <li>
            If the connection drops or you get a <Mono>5xx</Mono> or a timeout, send exactly the same request again with the
            same reference. If the first one got through, you get its answer again with <Mono>“replayed”: true</Mono>, and
            nothing is sent twice.
          </li>
          <li>
            The same reference with a different body is refused with <Mono>reference_conflict</Mono>.
          </li>
          <li>A refused request doesn’t use up its reference: fix the problem and send it again with the same one.</li>
          <li>
            A reference is remembered for 12 months: for 90 days with its details in the Activity tab, then as a scrambled
            copy. After 12 months it counts as new.
          </li>
        </List>
      </GuideSection>
    </>
  )
}
