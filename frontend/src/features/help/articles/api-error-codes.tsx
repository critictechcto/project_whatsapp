// Guide: every error code of the developer API (a page of the developer-api group). The codes and their
// HTTP status come from config/developerApiErrors.ts (the dashboard's Activity tab links a refused
// request to `#error-<code>` here); what each means and what to do is written below, one entry per code,
// so a new code fails the type check until it is explained. Backend: docs/contracts/developer-api.md
// ("Errors", "Rate limits", "Security" 4 to 7, "Review fixes").
import type { ReactNode } from 'react'
import { FAILURE_PAGES } from '../../../components/app/whatsapp/failureCodes'
import { apiErrorAnchor, DEVELOPER_API_ERRORS, type DeveloperApiErrorCode } from '../../../config/developerApiErrors'
import { site } from '../../../config/site'
import { Mono } from '../components/Code'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'

type Explanation = { means: ReactNode; todo: ReactNode }

/** What each code means and what to do about it. */
const explanations: Record<DeveloperApiErrorCode, Explanation> = {
  invalid: {
    means: 'A field is missing or wrong, or the body has a field the API doesn’t take.',
    todo: (
      <>
        <Mono>details</Mono> names each field with what is wrong. Fix those fields and send the request again.
      </>
    ),
  },
  invalid_phone: {
    means: (
      <>
        <Mono>phone</Mono> (or <Mono>from_number</Mono>) isn’t in E.164 form: +, the country code, then the number, digits
        only.
      </>
    ),
    todo: (
      <>
        Send the number with + and the country code, like <Mono>+919876543210</Mono>. {site.name} never guesses the
        country code.
      </>
    ),
  },
  permission_required: {
    means: (
      <>
        <Mono>whatsapp_permission</Mono> isn’t <Mono>true</Mono>.
      </>
    ),
    todo: (
      <>
        Send <Mono>whatsapp_permission: true</Mono>, and only when the person ticked the WhatsApp box:{' '}
        <GuideLink slug="api-templates-and-permission" hash="permission">
          ask for permission
        </GuideLink>
        .
      </>
    ),
  },
  marketing_permission_required: {
    means: (
      <>
        The template is a marketing template and the request has no <Mono>marketing_permission: true</Mono>.
      </>
    ),
    todo: (
      <>
        Send <Mono>marketing_permission: true</Mono> only when the person ticked the separate box for offers. Without it,
        don’t send them this template.
      </>
    ),
  },
  api_key_in_wrong_place: {
    means: 'The key was in the URL or in the body.',
    todo: (
      <>
        Send it only in the <Mono>Authorization</Mono> header. If the key was in a URL, cancel it and create a new one:{' '}
        <GuideLink slug="api-key-security" hash="key-leaked">
          if a key leaked
        </GuideLink>
        .
      </>
    ),
  },
  workspace_header_not_allowed: {
    means: (
      <>
        The request had an <Mono>X-Workspace-ID</Mono> header.
      </>
    ),
    todo: 'Don’t send it: the key decides the workspace.',
  },
  language_required: {
    means: 'The template’s name exists in several languages.',
    todo: (
      <>
        Add <Mono>language</Mono>. <Mono>details.languages</Mono> lists the languages of that name.
      </>
    ),
  },
  template_category_not_supported: {
    means: 'The template is an authentication (one-time code) template. The API can’t send those.',
    todo: (
      <>
        Use another template: <GuideLink slug="api-templates-and-permission" hash="template-categories" />.
      </>
    ),
  },
  template_not_supported: {
    means: (
      <>
        The template needs a header file, a button value, named variables such as <Mono>{'{{first_name}}'}</Mono> or
        something else the API can’t fill yet.
      </>
    ),
    todo: (
      <>
        The message says why. Use a template with numbered variables (<Mono>{'{{1}}'}</Mono>) and none of those:{' '}
        <GuideLink slug="api-templates-and-permission" hash="template-categories" />.
      </>
    ),
  },
  wrong_value_count: {
    means: (
      <>
        <Mono>values</Mono> has the wrong number of items.
      </>
    ),
    todo: (
      <>
        <Mono>details</Mono> has <Mono>expected</Mono> and <Mono>given</Mono>. Send one value for each{' '}
        <Mono>{'{{1}}'}</Mono>, <Mono>{'{{2}}'}</Mono>… of the template, in order.
      </>
    ),
  },
  invalid_api_key: {
    means: 'The key is missing, wrong or cancelled. The answer is the same for all three.',
    todo: (
      <>
        Check that the <Mono>Authorization</Mono> header is <Mono>Bearer</Mono> and the key from your server’s settings. A
        cancelled key can’t be used again:{' '}
        <GuideLink slug="api-create-key" hash="create-key">
          create a new key
        </GuideLink>
        .
      </>
    ),
  },
  template_not_found: {
    means: 'No template with that name (and language) on the sending number’s account.',
    todo: (
      <>
        Use the name as it appears on the Templates page. <Mono>details.languages</Mono> lists the languages that name has,
        if any.
      </>
    ),
  },
  phone_number_not_found: {
    means: (
      <>
        <Mono>from_number</Mono> isn’t one of your WhatsApp numbers.
      </>
    ),
    todo: (
      <>
        Use the number as the WhatsApp page shows it, with + and the country code, or leave <Mono>from_number</Mono> out to
        send from your default number.
      </>
    ),
  },
  reference_conflict: {
    means: 'The reference was already used for a different message.',
    todo: (
      <>
        Use a new reference for a new message. To retry the same message, send exactly the same body:{' '}
        <GuideLink slug="api-send-message" hash="reference" />.
      </>
    ),
  },
  trial_required: {
    means: 'The trial or a plan isn’t paid yet.',
    todo: (
      <>
        Pay for the trial or a plan, then send again: <GuideLink slug="upchatz-trial-and-plans" />.
      </>
    ),
  },
  plan_ended: {
    means: 'Your plan has ended.',
    todo: (
      <>
        Choose a plan to send messages again: <GuideLink slug="upchatz-trial-and-plans" />.
      </>
    ),
  },
  feature_not_available: {
    means: 'Marketing templates need a plan with campaigns.',
    todo: 'Change to a plan with campaigns, or send a utility template.',
  },
  template_not_approved: {
    means: 'The template isn’t approved by Meta (yet).',
    todo: 'Wait until Meta approves it, or use another approved template.',
  },
  whatsapp_not_connected: {
    means: 'No default number, or the WhatsApp account must reconnect.',
    todo: (
      <>
        Check the WhatsApp page in {site.name}: <GuideLink slug="connect-whatsapp-number" />.
      </>
    ),
  },
  phone_number_not_registered: {
    means: 'The sending number isn’t registered for sending.',
    todo: 'Check the number on the WhatsApp page.',
  },
  contact_opted_out: {
    means: 'The person opted out of your messages, for example by sending STOP.',
    todo: 'Don’t send them more. They get nothing, whatever you send.',
  },
  quota_exceeded: {
    means: 'A new contact would pass your plan’s contact limit.',
    todo: (
      <>
        <Mono>details</Mono> has the limit and how many are used. See <GuideLink slug="upchatz-trial-and-plans" />.
      </>
    ),
  },
  length_required: {
    means: (
      <>
        The request had no <Mono>Content-Length</Mono> header.
      </>
    ),
    todo: (
      <>
        Send a <Mono>Content-Length</Mono> header. Chunked bodies are refused.
      </>
    ),
  },
  request_too_large: {
    means: 'The body is over 16 KB.',
    todo: (
      <>
        Send only the fields the API takes: <GuideLink slug="api-send-message" hash="send" />.
      </>
    ),
  },
  unsupported_media_type: {
    means: 'The body isn’t JSON.',
    todo: (
      <>
        Send JSON with <Mono>Content-Type: application/json</Mono>.
      </>
    ),
  },
  throttled: {
    means: 'Too many requests a minute.',
    todo: (
      <>
        Wait for <Mono>Retry-After</Mono> seconds, then send again. <Mono>details.limit</Mono> says which limit:{' '}
        <Mono>key</Mono>, <Mono>workspace</Mono> or <Mono>ip</Mono>:{' '}
        <GuideLink slug="api-activity-and-limits" hash="limits">
          the limits
        </GuideLink>
        . <Mono>ip</Mono>: too many wrong keys from one address.
      </>
    ),
  },
  daily_limit_reached: {
    means: 'Your daily limit on accepted messages is reached.',
    todo: (
      <>
        Wait for <Mono>Retry-After</Mono> seconds, or an owner or admin raises the limit on the API page:{' '}
        <GuideLink slug="api-activity-and-limits" hash="limits">
          the limits
        </GuideLink>
        .
      </>
    ),
  },
  server_error: {
    means: 'Something went wrong on our side.',
    todo: (
      <>
        Send the same request again with the same reference: nothing is sent twice. If it keeps happening, email{' '}
        <TextLink href={`mailto:${site.email.support}`}>{site.email.support}</TextLink> with the <Mono>X-Request-Id</Mono>.
      </>
    ),
  },
}

/** The status sections of the page, in order, and the HTTP statuses each lists. */
const STATUS_SECTIONS: { id: string; statuses: readonly number[] }[] = [
  { id: 'status-400', statuses: [400] },
  { id: 'status-401', statuses: [401] },
  { id: 'status-404', statuses: [404] },
  { id: 'status-409', statuses: [409] },
  { id: 'status-body', statuses: [411, 413, 415] },
  { id: 'status-429', statuses: [429] },
  { id: 'status-500', statuses: [500] },
]

/** One code: its status and name as the heading, then what it means and what to do. */
function ErrorCard({ status, code }: { status: number; code: DeveloperApiErrorCode }) {
  const { means, todo } = explanations[code]
  return (
    <div id={apiErrorAnchor(code) ?? undefined} className="scroll-mt-24 rounded-lg border border-line-2 px-4 py-4 md:px-5">
      <h3 className="flex flex-wrap items-baseline gap-x-2 gap-y-1 font-mono text-[15px] font-semibold leading-snug text-ink">
        <span className="rounded-full border border-line px-2 py-0.5 text-[13px] font-medium text-muted">
          <span className="sr-only">HTTP </span>
          {status}
        </span>
        <span className="min-w-0 [overflow-wrap:anywhere]">{code}</span>
      </h3>
      <dl className="mt-3 space-y-3 text-[16px] leading-[1.65]">
        <Item term="What it means">{means}</Item>
        <Item term="What to do">{todo}</Item>
      </dl>
    </div>
  )
}

function Item({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-[13px] font-semibold uppercase tracking-[0.06em] text-muted">{term}</dt>
      <dd className="mt-0.5 text-ink-2">{children}</dd>
    </div>
  )
}

export default function ApiErrorCodes() {
  return (
    <>
      <GuideSection id="errors">
        <p>
          Every error looks like <Mono>{'{"error": {"code", "message", "details"}}'}</Mono>. Act on the <Mono>code</Mono>: it
          doesn’t change. The message is for people and may be reworded. <Mono>details</Mono> always has the{' '}
          <Mono>request_id</Mono>, plus any fields named below.
        </p>
        <p>A refused request doesn’t use up its reference: fix the problem and send it again with the same one.</p>
      </GuideSection>

      {STATUS_SECTIONS.map((section) => (
        <GuideSection key={section.id} id={section.id}>
          {DEVELOPER_API_ERRORS.filter((error) => section.statuses.includes(error.status)).map((error) => (
            <ErrorCard key={error.code} status={error.status} code={error.code} />
          ))}
        </GuideSection>
      ))}

      <GuideSection id="after-accepted">
        <p>
          A message that was accepted can still fail later, before it goes out. These codes aren’t HTTP errors: they show in
          the <Ui>Activity</Ui> tab (<GuideLink slug="api-activity-and-limits" hash="results" />).
        </p>
        <List>
          <li>
            <Mono>template_now_marketing</Mono>: Meta changed the template’s category to marketing.
          </li>
          <li>
            <Mono>api_key_cancelled</Mono>: the key was cancelled before the message went out.
          </li>
          <li>
            <Mono>feature_not_available</Mono>: your plan lost campaigns.
          </li>
          <li>
            <Mono>template_not_supported</Mono>: Meta moved the template to a category the API can’t send.
          </li>
        </List>
        <p>
          What to do about each: <GuideLink slug={FAILURE_PAGES['stopped-by-upchatz']} hash="stopped-by-upchatz" />.
        </p>
      </GuideSection>
    </>
  )
}
