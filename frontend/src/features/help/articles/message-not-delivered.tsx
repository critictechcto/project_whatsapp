// Guide: why a WhatsApp message failed. The dashboard links each failed message, campaign recipient,
// failure reason in Analytics and undelivered order update to its section here (helpUrl with the
// anchor from components/app/whatsapp/failureCodes.ts). Section titles and codes come from that list;
// the longer text from ../failedMessages.ts. Every code gets an anchor `#code-<code>`, so links never
// break when codes share a section. Static markup only: the jump list works without JavaScript.
import type { ReactNode } from 'react'
import { site } from '../../../config/site'
import { FAILURE_GUIDE_SLUG, failureLabelOf, OTHER_CODE_ANCHOR } from '../../../components/app/whatsapp/failureCodes'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, TextLink } from '../components/prose'
import { guideBySlug, guideLabel } from '../registry'
import {
  entriesFor,
  fixerLabels,
  metaCodesOf,
  resendLabels,
  sectionsIn,
  type FailureGroupId,
  type FailureSection,
} from '../failedMessages'

const groups: FailureGroupId[] = ['customer', 'marketing-rules', 'template', 'your-account', 'payment', 'stopped-by-upchatz', 'meta-problem']

const resendTone = {
  yes: 'border-accent/50 bg-accent-soft/50 text-accent-2',
  wait: 'border-amber/50 bg-amber-soft/60 text-ink',
  no: 'border-signal/40 bg-signal-soft/55 text-signal',
} as const

const chip =
  'inline-flex min-h-8 items-center rounded-full border border-line bg-card px-3 text-[13.5px] text-ink no-underline hover:border-accent hover:text-accent-2 justify-center pointer-coarse:min-h-11 pointer-coarse:min-w-11'

export default function MessageNotDelivered() {
  return (
    <>
      <GuideSection id="find-your-code">
        <p>
          When a message fails, {site.name} shows the reason under it, often with a code from Meta, such as 131049. Find
          the code below to see what it means, whether you can send it again and who can fix it. Messages {site.name}{' '}
          stopped itself say <strong className="font-semibold text-ink">Not sent</strong> and have no code.
        </p>
        <p>
          To send again: under a failed text message in the Inbox, press{' '}
          <strong className="font-semibold text-ink">Retry as a new message</strong>. For other messages, write the message
          again in the conversation or press <strong className="font-semibold text-ink">Send template</strong>. For a
          campaign, make a new campaign for those contacts.
        </p>
        <p>
          New to words like template, quality rating or Messaging account? See{' '}
          <GuideLink slug="words-explained" hash="whatsapp-words" />.
        </p>
        <Callout tone="tip" title="A few failures are normal; most failing means something needs fixing">
          <p>
            Some customers change numbers or don’t use WhatsApp, so a few failed messages are normal. If most of your
            messages fail, look for the code that shows up most in <strong className="font-semibold">Analytics</strong> and
            fix that first.
          </p>
        </Callout>
        <p>
          Under Meta’s current pricing, Meta charges for messages that are delivered, so a message that wasn’t delivered
          shouldn’t be charged.
        </p>
        <nav aria-label="Find your code" className="rounded-lg border border-line-2 bg-paper-2/50 px-4 py-4">
          <ul className="space-y-4">
            {groups.map((group) => (
              <li key={group}>
                <p className="text-[14px] font-semibold text-ink">{headingTitle(group)}</p>
                <ul className="mt-2 flex flex-wrap gap-2">
                  {sectionsIn(group).flatMap((section) => chipsOf(section))}
                </ul>
              </li>
            ))}
            <li>
              <a href={`#${OTHER_CODE_ANCHOR}`} className="text-[15px] font-medium text-accent-2 underline underline-offset-[3px]">
                My code isn’t listed
              </a>
            </li>
          </ul>
        </nav>
      </GuideSection>

      {groups.map((group) => (
        <GuideSection key={group} id={group}>
          {sectionsIn(group).map((section) => (
            <CodeSection key={section.anchor} section={section} />
          ))}
        </GuideSection>
      ))}

      <GuideSection id={OTHER_CODE_ANCHOR}>
        <p>
          If you see a code that isn’t on this page, or no code at all, write to us at{' '}
          <TextLink href={`mailto:${site.email.support}`}>{site.email.support}</TextLink>. Send the code, the customer’s
          number and the time the message failed, and we check it with you.
        </p>
        <p>
          Problems while connecting your number are in <GuideLink slug="setup-problems" />.
        </p>
      </GuideSection>
    </>
  )
}

function headingTitle(group: FailureGroupId) {
  return guideBySlug(FAILURE_GUIDE_SLUG)?.headings.find((heading) => heading.id === group)?.title ?? group
}

/** Links in the jump list: each Meta code, or the short name of an UpChatz code. */
function chipsOf(section: FailureSection) {
  const codes = metaCodesOf(section.anchor)
  if (codes.length === 0) {
    return [
      <li key={section.anchor}>
        <a href={`#${section.anchor}`} className={chip}>
          {section.chip ?? section.anchor}
        </a>
      </li>,
    ]
  }
  // The main code always; other long codes from sm up only (short ones like 1 or 33 never), so a phone
  // shows one chip per section. Every code keeps its anchor in the section.
  return codes
    .filter((code, index) => index === 0 || code.length >= 3)
    .map((code, index) => (
      <li key={code} className={index === 0 ? undefined : 'hidden sm:block'}>
        <a href={`#code-${code}`} className={`${chip} font-mono`}>
          {code}
        </a>
      </li>
    ))
}

function CodeSection({ section }: { section: FailureSection }) {
  const [primary] = entriesFor(section.anchor)
  const codes = metaCodesOf(section.anchor)
  // Codes sharing this section get an anchor of their own, so `#code-368` lands here too.
  const aliases = codes.filter((code) => `code-${code}` !== section.anchor)
  const guide = section.guide ? guideBySlug(section.guide.slug) : undefined
  return (
    <div id={section.anchor} className="scroll-mt-24 rounded-lg border border-line-2 px-4 py-4 md:px-5">
      {aliases.map((code) => (
        <span key={code} id={`code-${code}`} className="block scroll-mt-24" aria-hidden="true" />
      ))}
      <h3 className="font-display text-[1.1rem] font-semibold leading-snug tracking-[-0.01em] text-ink">
        {codes.length > 0 && <span className="mr-2 font-mono text-[15px] font-medium text-muted">{codes.join(', ')}</span>}
        {primary ? failureLabelOf(primary) : section.anchor}
      </h3>
      <dl className="mt-3 space-y-3 text-[16px] leading-[1.65]">
        <Item term="What it means">{section.means}</Item>
        {section.why && <Item term="Why it happens">{section.why}</Item>}
        <Item term="What to do">
          {section.todo}
          {guide && (
            <>
              {' '}
              Full steps: <GuideLink slug={guide.slug} hash={section.guide?.hash}>{guideLabel(guide)}</GuideLink>.
            </>
          )}
        </Item>
        <Item term="Can I resend?">
          <span className={`mr-2 inline-block rounded-full border px-2 py-0.5 text-[13px] font-semibold ${resendTone[section.resend.answer]}`}>
            {resendLabels[section.resend.answer]}
          </span>
          {section.resend.text}
        </Item>
        <Item term="Who can fix it">{section.who.map((who) => fixerLabels[who]).join(' and ')}</Item>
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
