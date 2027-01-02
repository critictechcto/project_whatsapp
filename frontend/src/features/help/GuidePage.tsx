import { Suspense } from 'react'
import { articles } from './articles'
import { Breadcrumb, PrevNext, StillStuck } from './components/GuideFooter'
import { HelpLayout } from './components/HelpLayout'
import { OnThisPageFoldOut } from './components/OnThisPage'
import { CurrentGuide } from './components/context'
import { GuideBody } from './components/prose'
import { formatCheckedDate, neighbours, type HelpGuide } from './registry'
import { guideMeta, helpPagePath } from './seo'

/** A guide: breadcrumb, title, summary, last-checked date, its sections, contact, Previous and Next. */
export function GuidePage({ guide }: { guide: HelpGuide }) {
  const { previous, next } = neighbours(guide.slug)
  const Article = articles[guide.slug]
  const headings = guide.headings
  const meta = guideMeta(guide)

  return (
    <HelpLayout
      meta={{ ...meta, noindex: guide.status !== 'published', canonicalPath: helpPagePath(guide.slug) }}
      currentSlug={guide.slug}
      moved={guide.moved}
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
        {guide.audience && (
          <p className="mt-4 text-[15.5px] leading-[1.6] text-ink-2">
            <strong className="font-semibold text-ink">Written for</strong> {guide.audience}.
          </p>
        )}
        {guide.lastChecked && (
          <p className="mt-4 text-[14px] text-muted">
            Last checked <time dateTime={guide.lastChecked}>{formatCheckedDate(guide.lastChecked)}</time>
          </p>
        )}
        {headings.length > 0 && <OnThisPageFoldOut headings={headings} className="mt-7 xl:hidden" />}

        <GuideBody>
          <div className="mt-10 md:mt-12">
            <CurrentGuide value={guide}>
              {Article && (
                <Suspense fallback={<div className="min-h-[60vh]" />}>
                  <Article />
                </Suspense>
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
