import { Suspense } from 'react'
import { site } from '../../config/site'
import { articles } from './articles'
import { Callout } from './components/Callout'
import { Breadcrumb, PrevNext, StillStuck } from './components/GuideFooter'
import { HelpLayout } from './components/HelpLayout'
import { OnThisPageFoldOut } from './components/OnThisPage'
import { CurrentGuide } from './components/context'
import { GuideBody, TextLink } from './components/prose'
import { formatCheckedDate, neighbours, type HelpGuide } from './registry'
import { guideMeta, helpPagePath } from './seo'

/** The page of a guide that is listed but not written yet. */
function BeingWritten() {
  return (
    <Callout tone="important" title="This guide is being written">
      <p>
        Until it is ready, the <TextLink href={site.links.setupChecklist}>setup checklist</TextLink> lists everything you
        need, and we are glad to help you with this step:{' '}
        <TextLink href={`${site.links.contact}#support`}>contact us</TextLink>.
      </p>
    </Callout>
  )
}

/** A guide: breadcrumb, title, summary, last-checked date, its sections, contact, Previous and Next. */
export function GuidePage({ guide }: { guide: HelpGuide }) {
  const { previous, next } = neighbours(guide.slug)
  const published = guide.status === 'published'
  const Article = published ? articles[guide.slug] : undefined
  const headings = published ? guide.headings : []
  const meta = guideMeta(guide)

  return (
    <HelpLayout
      meta={{ ...meta, noindex: !published, canonicalPath: helpPagePath(guide.slug) }}
      currentSlug={guide.slug}
      onThisPage={headings.length > 0 ? headings : undefined}
    >
      <article aria-labelledby="guide-title" className="max-w-[40rem]">
        <Breadcrumb guide={guide} />
        <h1
          id="guide-title"
          className="mt-3 font-display text-[2rem] font-semibold leading-[1.08] tracking-[-0.028em] text-ink text-balance md:text-[2.55rem]"
        >
          {guide.title}
        </h1>
        <p className="mt-4 text-[17.5px] leading-[1.6] text-ink-2 text-pretty md:text-[19px]">{guide.description}</p>
        {guide.lastChecked && (
          <p className="mt-4 text-[14px] text-muted">
            Last checked <time dateTime={guide.lastChecked}>{formatCheckedDate(guide.lastChecked)}</time>
          </p>
        )}
        {headings.length > 0 && <OnThisPageFoldOut headings={headings} className="mt-7 xl:hidden" />}

        <GuideBody>
          <div className="mt-10 md:mt-12">
            <CurrentGuide value={guide}>
              {Article ? (
                <Suspense fallback={<div className="min-h-[60vh]" />}>
                  <Article />
                </Suspense>
              ) : (
                <BeingWritten />
              )}
            </CurrentGuide>
          </div>
        </GuideBody>

        <div className="mt-16 space-y-10">
          <StillStuck />
          <PrevNext previous={previous} next={next} />
        </div>
      </article>
    </HelpLayout>
  )
}
