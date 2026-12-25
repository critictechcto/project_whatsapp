import { useId } from 'react'
import { helpHref, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { guideLabel, guidesInTopic, helpTopics } from '../registry'

/** Every topic with its guides, in reading order; the open guide is marked as the current page. */
export function TopicMenu({ currentSlug, home = false }: { currentSlug?: string; home?: boolean }) {
  const id = useId()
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
                {guidesInTopic(topic.id).map((guide) => {
                  const current = guide.slug === currentSlug
                  return (
                    <li key={guide.slug}>
                      <a
                        href={helpHref(guide.slug)}
                        aria-current={current ? 'page' : undefined}
                        className={cn(
                          '-ml-px flex min-h-9 items-center border-l-2 py-1.5 pl-3.5 leading-snug touch:min-h-11',
                          current
                            ? 'border-accent font-semibold text-ink'
                            : 'border-transparent text-muted hover:border-ink/25 hover:text-ink',
                        )}
                      >
                        {guideLabel(guide)}
                      </a>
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
