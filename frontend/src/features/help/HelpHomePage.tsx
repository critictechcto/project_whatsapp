import { cn } from '../../lib/cn'
import { helpHref } from '../../config/site'
import { StillStuck } from './components/GuideFooter'
import { helpContainer, HelpLayout } from './components/HelpLayout'
import { SearchBox } from './components/SearchBox'
import { childGuides, guideLabel, helpGuides, helpTopics, mainGuidesInTopic } from './registry'
import { HELP_CENTRE_NAME, helpHomeMeta, helpPagePath } from './seo'

/** The first guide of the setup path: "New here? Start with step 1". */
const FIRST_STEP_SLUG = 'how-setup-works'

/** `/help/`: search, where to begin, and every topic with its guides. */
export function HelpHomePage() {
  const firstStep = helpGuides.find((guide) => guide.slug === FIRST_STEP_SLUG)!

  return (
    <HelpLayout meta={{ ...helpHomeMeta, noindex: false, canonicalPath: helpPagePath() }} home>
      <div className="border-b border-line">
        <div className={cn(helpContainer, 'pb-12 pt-12 md:pb-16 md:pt-20')}>
          <div className="max-w-[44rem]">
            <h1 className="font-display text-[2.3rem] font-semibold leading-[1.04] tracking-[-0.03em] text-ink text-balance md:text-[3.1rem]">
              {HELP_CENTRE_NAME}
            </h1>
            <p className="mt-5 max-w-[38rem] text-[17.5px] leading-[1.6] text-ink-2 text-pretty md:text-[19px]">
              Step-by-step guides that take you from no Meta account to your first WhatsApp message. Each step names the
              button to press and what you should see.
            </p>
            <SearchBox size="large" className="mt-8" />
          </div>
        </div>
      </div>

      <div className={cn(helpContainer, 'pb-16 pt-10 md:pt-14')}>
        <a
          href={helpHref(firstStep.slug)}
          className="group grid max-w-[44rem] grid-cols-[2.25rem_minmax(0,1fr)] gap-x-4 rounded-lg border border-ink/80 bg-card px-4 py-4 hover:border-ink sm:px-5"
        >
          <span
            aria-hidden="true"
            className="grid size-9 place-items-center rounded-full border-[1.5px] border-ink font-display text-[16px] font-semibold text-ink"
          >
            1
          </span>
          <span className="min-w-0 pt-0.5">
            <span className="block font-display text-[1.15rem] font-semibold leading-snug tracking-[-0.012em] text-ink">
              New here? Start with step 1
            </span>
            <span className="mt-1 block text-[15.5px] leading-[1.55] text-ink-2">
              <span className="font-medium text-ink underline decoration-ink/30 underline-offset-[3px] group-hover:decoration-ink">
                {firstStep.title}
              </span>
              : the whole path, what to keep ready and what costs money.
            </span>
          </span>
        </a>

        <div className="mt-14 grid gap-x-12 gap-y-12 md:grid-cols-2 xl:grid-cols-3">
          {helpTopics.map((topic) => (
            <section key={topic.id} id={topic.id} aria-labelledby={`${topic.id}-title`} className="scroll-mt-24">
              <h2
                id={`${topic.id}-title`}
                className="border-b border-line pb-3 font-display text-[1.35rem] font-semibold tracking-[-0.018em] text-ink"
              >
                {topic.title}
              </h2>
              <ul className="mt-2 divide-y divide-line-2">
                {mainGuidesInTopic(topic.id).map((guide) => {
                  const pages = childGuides(guide.slug)
                  return (
                    <li key={guide.slug} className={pages.length > 0 ? 'pb-3' : undefined}>
                      <a href={helpHref(guide.slug)} className="group block py-3.5">
                        <span className="block text-[16px] font-medium leading-snug text-ink underline decoration-transparent underline-offset-[3px] group-hover:decoration-ink/40">
                          {guideLabel(guide)}
                        </span>
                        <span className="mt-1 hidden text-[14.5px] leading-[1.55] text-muted md:block">{guide.description}</span>
                      </a>
                      {pages.length > 0 && (
                        // A split guide's pages, as a short list under it.
                        <ul aria-label={`${guideLabel(guide)}: pages`} className="-mt-1 space-y-0.5 border-l border-line pl-3.5">
                          {pages.map((page) => (
                            <li key={page.slug}>
                              <a
                                href={helpHref(page.slug)}
                                className="flex min-h-8 items-center text-[14.5px] leading-snug text-ink-2 underline decoration-transparent underline-offset-[3px] hover:text-ink hover:decoration-ink/40 touch:min-h-11"
                              >
                                {guideLabel(page)}
                              </a>
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  )
                })}
              </ul>
            </section>
          ))}
        </div>

        <div className="mt-16 max-w-[44rem]">
          <StillStuck />
        </div>
      </div>
    </HelpLayout>
  )
}
