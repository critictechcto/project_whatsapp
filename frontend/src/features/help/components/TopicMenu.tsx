import { useId } from 'react'
import { helpHref, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { childGuides, guideBySlug, guideLabel, helpTopics, mainGuidesInTopic, type HelpGuide } from '../registry'

const itemLink = '-ml-px flex min-h-9 items-center border-l-2 py-1.5 leading-snug touch:min-h-11'

/**
 * Every topic with its guides, in reading order; the open guide is marked as the current page. The
 * pages of a split guide show under its main page only while one of them is open, so the menu stays
 * short on phones.
 */
export function TopicMenu({ currentSlug, home = false }: { currentSlug?: string; home?: boolean }) {
  const id = useId()
  const current = currentSlug ? guideBySlug(currentSlug) : undefined
  const openGroup = current?.parent ?? current?.slug
  return (
    <nav aria-label="Help topics" className="text-[14.5px] touch:text-[15.5px]">
      <a
        href={site.links.help}
        aria-current={home ? 'page' : undefined}
        className={cn(
          'flex min-h-9 items-center font-medium touch:min-h-11',
          home ? 'text-ink' : 'text-muted hover:text-ink',
        )}
      >
        Help Centre home
      </a>
      <ul className="mt-5 space-y-6">
        {helpTopics.map((topic) => {
          const headingId = `${id}-${topic.id}`
          return (
            <li key={topic.id}>
              <p id={headingId} className="font-semibold text-ink">
                {topic.title}
              </p>
              <ul aria-labelledby={headingId} className="mt-1.5 border-l border-line">
                {mainGuidesInTopic(topic.id).map((guide) => {
                  const pages = guide.slug === openGroup ? childGuides(guide.slug) : []
                  return (
                    <li key={guide.slug}>
                      <MenuLink guide={guide} current={guide.slug === currentSlug} />
                      {pages.length > 0 && (
                        <ul aria-label={`${guideLabel(guide)}: pages`} className="mb-1">
                          {pages.map((page) => (
                            <li key={page.slug}>
                              <MenuLink guide={page} current={page.slug === currentSlug} nested />
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  )
                })}
              </ul>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}

function MenuLink({ guide, current, nested = false }: { guide: HelpGuide; current: boolean; nested?: boolean }) {
  return (
    <a
      href={helpHref(guide.slug)}
      aria-current={current ? 'page' : undefined}
      className={cn(
        itemLink,
        nested ? 'pl-7 text-[14px] touch:text-[15px]' : 'pl-3.5',
        current ? 'border-accent font-semibold text-ink' : 'border-transparent text-muted hover:border-ink/25 hover:text-ink',
      )}
    >
      {guideLabel(guide)}
    </a>
  )
}
