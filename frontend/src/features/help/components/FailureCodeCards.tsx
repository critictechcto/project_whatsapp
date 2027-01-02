// The code cards of the failed-message guide's pages (articles/failed-*.tsx): one card per section of
// features/help/failedMessages.ts, titled and numbered from the dashboard's list (failureCodes.ts).
// Every one of Meta's codes gets an anchor `#code-<code>`, so links never break when codes share a card.
// Imported only by those articles, so the long text stays out of the help centre's own chunk.
import { use, type ReactNode } from 'react'
import { failureLabelOf } from '../../../components/app/whatsapp/failureCodes'
import { entriesFor, fixerLabels, metaCodesOf, resendLabels, sectionsIn, type FailureGroupId, type FailureSection } from '../failedMessages'
import { guideBySlug, guideLabel } from '../registry'
import { CurrentGuide } from './context'
import { GuideLink, GuideSection } from './prose'

const GROUPS: readonly FailureGroupId[] = ['customer', 'marketing-rules', 'template', 'your-account', 'payment', 'stopped-by-upchatz', 'meta-problem']

const isGroup = (id: string): id is FailureGroupId => (GROUPS as readonly string[]).includes(id)

const resendTone = {
  yes: 'border-accent/50 bg-accent-soft/50 text-accent-2',
  wait: 'border-amber/50 bg-amber-soft/60 text-ink',
  no: 'border-signal/40 bg-signal-soft/55 text-signal',
} as const

/**
 * The current page's group headings (its registry `headings` that are failure groups), each with the
 * cards of its codes: the whole text of a cause's page.
 */
export function FailureGroupSections() {
  const guide = use(CurrentGuide)
  if (!guide) throw new Error('help: FailureGroupSections outside a guide')
  return guide.headings
    .filter((heading) => isGroup(heading.id))
    .map((heading) => (
      <GuideSection key={heading.id} id={heading.id}>
        {sectionsIn(heading.id as FailureGroupId).map((section) => (
          <CodeCard key={section.anchor} section={section} />
        ))}
      </GuideSection>
    ))
}

/** One code: what it means, why, what to do, whether to resend and who can fix it. */
export function CodeCard({ section }: { section: FailureSection }) {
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
