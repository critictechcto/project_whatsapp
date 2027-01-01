// Guide: the developer API. From the dashboard: developer/DeveloperKeysPage.tsx (API page, Create key,
// "Your new key", I’ve saved the key, Cancel key, Creator has left, Daily limit) and
// developer/DeveloperActivityPage.tsx (Activity, New IP address). Backend: docs/contracts/developer-api.md.
// Meta (checked 1 January 2027, hedged): the opt-in page
// (developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in) says the opt-in must
// clearly state that the person is opting in and name the business; the template categorization page
// (…/whatsapp/templates/template-categorization) says mixed utility and marketing content is marketing
// and that Meta can change a template's category. Examples use fake numbers and no real key.
import type { ReactNode } from 'react'
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Problem, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

const ENDPOINT = 'https://app.upchatz.com/api/v1/developer/messages/'

const curl = `curl ${ENDPOINT} \\
  -H "Authorization: Bearer $UPCHATZ_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "phone": "+919876543210",
    "name": "Asha Rao",
    "template": "welcome",
    "language": "en",
    "values": ["Asha"],
    "whatsapp_permission": true,
    "reference": "signup-10045"
  }'`

const node = `// Node 18 or later, on your server only.
const response = await fetch("${ENDPOINT}", {
  method: "POST",
  headers: {
    Authorization: \`Bearer \${process.env.UPCHATZ_API_KEY}\`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    phone: "+919876543210",
    name: "Asha Rao",
    template: "welcome",
    language: "en",
    values: ["Asha"],
    whatsapp_permission: true,
    reference: \`signup-\${user.id}\`,
  }),
});
const result = await response.json();
if (!response.ok) {
  console.error(response.status, result.error.code, result.error.details?.request_id);
}`

const php = `<?php
// On your server only. The key comes from your server's settings, never from the page.
$body = json_encode([
    "phone" => "+919876543210",
    "name" => "Asha Rao",
    "template" => "welcome",
    "language" => "en",
    "values" => ["Asha"],
    "whatsapp_permission" => true,
    "reference" => "signup-" . $user_id,
]);
$ch = curl_init("${ENDPOINT}");
curl_setopt_array($ch, [
    CURLOPT_POST => true,
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_HTTPHEADER => [
        "Authorization: Bearer " . getenv("UPCHATZ_API_KEY"),
        "Content-Type: application/json",
    ],
    CURLOPT_POSTFIELDS => $body,
    CURLOPT_TIMEOUT => 15,
]);
$result = json_decode(curl_exec($ch), true);
$status = curl_getinfo($ch, CURLINFO_HTTP_CODE);
curl_close($ch);`

const python = `# Python 3 with the requests package, on your server only.
import os
import requests

response = requests.post(
    "${ENDPOINT}",
    headers={"Authorization": f"Bearer {os.environ['UPCHATZ_API_KEY']}"},
    json={
        "phone": "+919876543210",
        "name": "Asha Rao",
        "template": "welcome",
        "language": "en",
        "values": ["Asha"],
        "whatsapp_permission": True,
        "reference": f"signup-{user.id}",
    },
    timeout=15,
)
if response.status_code != 202:
    error = response.json()["error"]
    print(response.status_code, error["code"], error["details"].get("request_id"))`

const accepted = `{
  "id": "4b0f3c2e-8a51-4c7d-9e2f-1a6b3c5d7e90",
  "reference": "signup-10045",
  "status": "accepted",
  "message_id": "9d2e4f6a-1b3c-4d5e-8f7a-0b1c2d3e4f5a",
  "message_status": "queued",
  "phone": "+919876543210",
  "template": { "name": "welcome", "language": "en", "category": "UTILITY" },
  "created_at": "2027-01-01T10:15:00Z",
  "replayed": false
}`

function Code({ label, children }: { label: string; children: string }) {
  return (
    <figure className="my-4">
      <figcaption className="mb-1.5 text-[13px] font-medium text-muted">{label}</figcaption>
      <pre className="overflow-x-auto rounded-lg bg-ink px-4 py-3 font-mono text-[13px] leading-relaxed text-paper">
        <code>{children}</code>
      </pre>
    </figure>
  )
}

function Mono({ children }: { children: ReactNode }) {
  return <code className="rounded bg-paper-2 px-1 py-0.5 font-mono text-[0.9em] text-ink">{children}</code>
}

const errors: [string, string, string][] = [
  ['400', 'invalid', 'A field is missing or wrong. details names each field.'],
  ['400', 'invalid_phone', 'phone isn’t in E.164 form: +, the country code, then the number, digits only.'],
  ['400', 'permission_required', 'whatsapp_permission isn’t true.'],
  ['400', 'marketing_permission_required', 'A marketing template without marketing_permission: true.'],
  ['400', 'api_key_in_wrong_place', 'The key was in the URL or the body. Send it only in the Authorization header.'],
  ['400', 'workspace_header_not_allowed', 'Don’t send X-Workspace-ID: the key decides the workspace.'],
  ['400', 'language_required', 'The template exists in several languages: add language.'],
  ['400', 'template_category_not_supported', 'Authentication (one-time code) templates can’t be sent with the API.'],
  ['400', 'template_not_supported', 'The template needs a header file, a button value or something else the API can’t fill yet.'],
  ['400', 'wrong_value_count', 'values has the wrong number of items. details has expected and given.'],
  ['401', 'invalid_api_key', 'The key is missing, wrong or cancelled.'],
  ['404', 'template_not_found', 'No template with that name (and language) on the sending number’s account.'],
  ['404', 'phone_number_not_found', 'from_number isn’t one of your WhatsApp numbers.'],
  ['409', 'reference_conflict', 'The reference was already used for a different message.'],
  ['409', 'trial_required', 'The trial or a plan isn’t paid yet.'],
  ['409', 'plan_ended', 'Your plan has ended.'],
  ['409', 'feature_not_available', 'Marketing templates need a plan with campaigns.'],
  ['409', 'template_not_approved', 'The template isn’t approved by Meta (yet).'],
  ['409', 'whatsapp_not_connected', 'No default number, or the WhatsApp account must reconnect.'],
  ['409', 'phone_number_not_registered', 'The sending number isn’t registered for sending.'],
  ['409', 'contact_opted_out', 'The person opted out of your messages. Don’t send them more.'],
  ['409', 'quota_exceeded', 'A new contact would pass your plan’s contact limit.'],
  ['413', 'request_too_large', 'The body is over 16 KB.'],
  ['415', 'unsupported_media_type', 'Send JSON with Content-Type: application/json.'],
  ['429', 'throttled', 'Too many requests a minute. Wait for Retry-After seconds.'],
  ['429', 'daily_limit_reached', 'Your daily limit is reached. Wait for Retry-After, or raise the limit on the API page.'],
]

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
          <li>An approved template, made on the Templates page.</li>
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
          <li>Your server sends one request to {site.name} with their number, the template and a reference.</li>
          <li>
            {site.name} checks the key, your plan, the number and the permission, saves the contact, records the permission and
            queues the template. It answers <Mono>202</Mono> with <Mono>“status”: “accepted”</Mono>, or an error that says why.
          </li>
          <li>
            Accepted means queued, not delivered. Whether WhatsApp delivered it shows on the API page under{' '}
            <Ui>Activity</Ui>, usually within seconds.
          </li>
        </List>
      </GuideSection>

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
              For example as an environment variable called <Mono>UPCHATZ_API_KEY</Mono>. {site.name} shows the full key only
              this once; after you press <Ui>I’ve saved the key</Ui> nobody can see it again, not even us.
            </p>
          </Step>
        </Steps>
        <p>
          Every owner and admin gets an email when a key is created or cancelled. You can have several keys at once, so you
          can replace one without a gap: create a new key, put it on your website, then cancel the old one.
        </p>
      </GuideSection>

      <GuideSection id="template-categories">
        <p>
          Use the template’s name as it appears on the Templates page, and its <Mono>language</Mono> code when the name exists
          in more than one language. Put the values for <Mono>{'{{1}}'}</Mono>, <Mono>{'{{2}}'}</Mono>… in{' '}
          <Mono>values</Mono>, in order, as plain text.
        </p>
        <List>
          <li>
            <strong>Utility</strong> templates, such as an account confirmation or a welcome that only explains the account,
            work on every plan.
          </li>
          <li>
            <strong>Marketing</strong> templates need a plan with campaigns, and <Mono>marketing_permission: true</Mono> for
            people who agreed to offers.
          </li>
          <li>Authentication (one-time code) templates can’t be sent with the API.</li>
          <li>
            Templates that need a header picture, video or document, a value in a website button, or a copy-code button can’t
            be sent with the API yet.
          </li>
        </List>
        <Callout tone="important" title="Meta decides the category">
          <p>
            Under Meta’s current rules, a welcome message that also has an offer, a discount or a promotion is likely to be
            treated as marketing, and Meta can change a template’s category after approval, sometimes at once. {site.name}{' '}
            checks the category when your request arrives and again just before sending. If the template became marketing
            in between, the message isn’t sent unless your plan and the request allow marketing, and the Activity tab says
            why.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="permission">
        <p>
          Only message people who agreed. Meta’s current opt-in rules say the opt-in must clearly state that the person is agreeing
          to messages and must name your business. On your sign-up form, add a checkbox such as:
        </p>
        <blockquote className="border-l-4 border-line pl-4 text-ink">
          ☐ I agree to receive account updates from [your business name] on WhatsApp.
        </blockquote>
        <p>
          Send <Mono>whatsapp_permission: true</Mono> only when it is ticked. Keep your own record of who ticked it and
          when: {site.name} keeps its record of each request for 90 days.
        </p>
        <p>For offers and promotions, add a separate box, never ticked in advance:</p>
        <blockquote className="border-l-4 border-line pl-4 text-ink">
          ☐ Send me offers and news from [your business name] on WhatsApp.
        </blockquote>
        <p>
          Send <Mono>marketing_permission: true</Mono> only when this second box is ticked. {site.name} then records a
          marketing opt-in for the contact. Someone who opted out, for example by sending STOP, gets nothing, whatever you
          send: the API answers <Mono>contact_opted_out</Mono>.
        </p>
      </GuideSection>

      <GuideSection id="send">
        <Callout tone="warning" title="From your server only">
          <p>
            Call the API from your server, never from a web page, a browser or a phone app: anyone can read a key there. The
            API refuses browser calls, and a key in a URL or in the body is refused too.
          </p>
        </Callout>
        <p>
          Send a <Mono>POST</Mono> to <Mono>{ENDPOINT}</Mono> with the key in the <Mono>Authorization</Mono> header and a
          JSON body. The phone number must include the country code, like <Mono>+919876543210</Mono>: {site.name} never
          guesses it. The name is used only for a new contact and never replaces a name you already have.
        </p>
        <Code label="cURL">{curl}</Code>
        <Code label="Node.js">{node}</Code>
        <Code label="PHP">{php}</Code>
        <Code label="Python">{python}</Code>
        <p>
          The other fields: <Mono>from_number</Mono> (one of your WhatsApp numbers in the same form, when you have more than
          one; otherwise your default number is used). Nothing else is accepted, and the body can be at most 16 KB.
        </p>
        <Code label="The answer when it is accepted (202)">{accepted}</Code>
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

      <GuideSection id="results">
        <p>
          The <Ui>Activity</Ui> tab on the API page lists every request made with your keys in the last 90 days: sent or
          refused and why, the template, a masked phone number, the key and the request id. Failed messages link to{' '}
          <GuideLink slug="message-not-delivered" />.
        </p>
        <p>
          Each row shows the IP address the request came from, usually your website’s server, and marks a{' '}
          <Ui>New IP address</Ui> the first time a key is used from it. The Keys tab shows when and from which IP each key
          was last used.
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
          again.
        </p>
      </GuideSection>

      <GuideSection id="errors">
        <p>
          Every error looks like <Mono>{'{"error": {"code", "message", "details"}}'}</Mono>. Act on the <Mono>code</Mono>: it
          doesn’t change. The message is for people and may be reworded.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[32rem] border-collapse text-left text-[15px]">
            <caption className="sr-only">Error codes of the {site.name} API</caption>
            <thead>
              <tr className="border-b border-line">
                <th scope="col" className="py-2 pr-3 font-semibold">HTTP</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Code</th>
                <th scope="col" className="py-2 font-semibold">What it means</th>
              </tr>
            </thead>
            <tbody>
              {errors.map(([status, code, meaning]) => (
                <tr key={code} className="border-b border-line-2 align-top">
                  <td className="py-2 pr-3 font-mono text-[13px]">{status}</td>
                  <td className="py-2 pr-3 font-mono text-[13px] break-all">{code}</td>
                  <td className="py-2">{meaning}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          A message that was accepted can still fail later, for example <Mono>template_now_marketing</Mono> when Meta
          changed the template’s category, or <Mono>api_key_cancelled</Mono> when the key was cancelled before it went out.
          Those show in the Activity tab.
        </p>
      </GuideSection>

      <GuideSection id="key-safe">
        <List>
          <li>Keep the key in your server’s settings or secret store, not in your code repository.</li>
          <li>Send it only in the Authorization header, over HTTPS.</li>
          <li>Give each website or server its own key, so you can cancel one without stopping the others.</li>
          <li>Check the Activity tab now and then for IP addresses you don’t recognise.</li>
        </List>
      </GuideSection>

      <GuideSection id="key-leaked">
        <Steps label="If a key leaked">
          <Step title={<>Cancel it first: <Ui>Cancel key</Ui> on the API page</>} see="the key under Cancelled keys.">
            <p>
              It stops working at once, and messages it queued that haven’t gone out yet are not sent. If your website
              still needs to send, create a new key and put it on the website right after.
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
        <Problem title="A key shows Creator has left">
          <p>
            The person who made it is no longer in your workspace and may still have the key. Create a new key, update the
            website, then cancel this one.
          </p>
        </Problem>
      </GuideSection>
    </>
  )
}
