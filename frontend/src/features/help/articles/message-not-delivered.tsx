// Guide: why a WhatsApp message failed, the overview. The code finder links each code to its card on
// the page of its cause (articles/failed-*.tsx, `sectionHref`); the cards' text is in ../failedMessages.ts
// and their titles and codes in components/app/whatsapp/failureCodes.ts. Every anchor this page had
// before the split (group headings, sections, `#code-<code>`) stays here as an empty target next to the
// link to its new page (`MovedTargets`), so old links land on the right link without JavaScript; with
// JavaScript, HelpLayout forwards them. Static markup only.
import { helpHref, site } from '../../../config/site'
import { FAILURE_GUIDE_SLUG, OTHER_CODE_ANCHOR } from '../../../components/app/whatsapp/failureCodes'
import { Callout } from '../components/Callout'
import { MovedTargets } from '../components/GroupPages'
import { GuideLink, GuideSection, TextLink } from '../components/prose'
import { failureSections, metaCodesOf, pageOf, sectionHref, type FailureSection } from '../failedMessages'
import { childGuides, guideLabel, type HelpGuide } from '../registry'

const chip =
  'inline-flex min-h-8 items-center justify-center rounded-full border border-line bg-card px-3 text-[13.5px] text-ink no-underline hover:border-accent hover:text-accent-2 touch:min-h-11 touch:min-w-11'

export default function MessageNotDelivered() {
  return (
    <>
      <GuideSection id="find-your-code">
        <p>
          When a message fails, {site.name} shows the reason under it, often with a code from Meta, such as 131049. Find
          the code below to see what it means, whether you can send it again and who can fix it. Messages {site.name}{' '}
          stopped itself say <strong className="font-semibold text-ink">Not sent</strong> and have no code.
        </p>
        <nav aria-label="Find your code" className="rounded-lg border border-line-2 bg-paper-2/50 px-4 py-4">
          <ul className="space-y-6">
            {childGuides(FAILURE_GUIDE_SLUG).map((page) => (
              <FinderPage key={page.slug} page={page} />
            ))}
            <li>
              <a
                href={`#${OTHER_CODE_ANCHOR}`}
                className="text-[15px] font-medium text-accent-2 underline underline-offset-[3px] touch:inline-flex touch:min-h-11 touch:items-center"
              >
                My code isn’t listed
              </a>
            </li>
          </ul>
        </nav>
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
      </GuideSection>

      <GuideSection id={OTHER_CODE_ANCHOR}>
        <p>
          If you see a code that isn’t in the list above, or no code at all, write to us at{' '}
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

/**
 * One page of causes in the finder: its link (with the targets of the old anchors that moved there),
 * then a chip per code, under each of its group headings when it has more than one.
 */
function FinderPage({ page }: { page: HelpGuide }) {
  const sections = failureSections.filter((section) => pageOf(section) === page.slug)
  const groups = page.headings.filter((heading) => sections.some((section) => section.group === heading.id))
  return (
    <li>
      <MovedTargets to={page.slug} />
      <h3 className="text-[15px] font-semibold leading-snug text-ink">
        <a
          href={helpHref(page.slug)}
          className="text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2 touch:inline-flex touch:min-h-11 touch:items-center"
        >
          {guideLabel(page)}
        </a>
      </h3>
      {groups.map((group) => (
        <div key={group.id} className="mt-2">
          {groups.length > 1 && <p className="text-[13px] font-medium text-muted">{group.title}</p>}
          <ul className="mt-1.5 flex flex-wrap gap-2">
            {sections.filter((section) => section.group === group.id).flatMap((section) => chipsOf(section))}
          </ul>
        </div>
      ))}
    </li>
  )
}

/** Links in the finder: each Meta code, or the short name of an UpChatz code, to its card on its page. */
function chipsOf(section: FailureSection) {
  const codes = metaCodesOf(section.anchor)
  if (codes.length === 0) {
    return [
      <li key={section.anchor}>
        <a href={sectionHref(section)} className={chip}>
          {section.chip ?? section.anchor}
        </a>
      </li>,
    ]
  }
  // The main code always; other long codes from sm up only (short ones like 1 or 33 never), so a phone
  // shows one chip per card. Every code keeps its anchor on the card.
  return codes
    .filter((code, index) => index === 0 || code.length >= 3)
    .map((code, index) => (
      <li key={code} className={index === 0 ? undefined : 'hidden sm:block'}>
        <a href={sectionHref(section, code)} className={`${chip} font-mono`}>
          {code}
        </a>
      </li>
    ))
}
