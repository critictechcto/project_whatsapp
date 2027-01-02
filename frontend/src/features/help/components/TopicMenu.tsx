import { ChevronRight } from 'lucide-react'
import { useEffect, useId, useLayoutEffect, useRef, useSyncExternalStore, type ReactNode } from 'react'
import { helpHref, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { childGuides, guideBySlug, guideLabel, helpTopics, mainGuidesInTopic, type HelpGuide, type HelpTopic, type TopicId } from '../registry'
import { isTopicOpen, setTopicOpen, subscribeTopicMenu, topicMenuServerSnapshot, topicMenuSnapshot } from './topicMenuState'

type MenuVariant = 'sidebar' | 'panel'

/** Row height: 36 px in the wide sidebar (44 px on touch screens), always 44 px in the phone menu. */
function rowHeight(variant: MenuVariant) {
  return variant === 'panel' ? 'min-h-11' : 'min-h-9 touch:min-h-11'
}

type TopicMenuProps = {
  currentSlug?: string
  /** On the help home: every topic stays unfolded, as on the page itself. */
  home?: boolean
  /** `panel`: the phone menu behind "Menu", with 44 px rows; it scrolls the current page into view. */
  variant?: MenuVariant
}

/**
 * Every topic with its guides, in reading order, and the pages of a split guide under its main page;
 * the open guide is marked as the current page. On a guide, each topic is a `<details>` section that
 * folds: the prerender opens only the current page's section, and every link stays in the markup, so
 * search engines and readers without JavaScript reach them all. Sections the reader opens or closes
 * are kept for the visit (topicMenuState.ts), applied after hydration so the markup matches.
 */
export function TopicMenu({ currentSlug, home = false, variant = 'sidebar' }: TopicMenuProps) {
  const id = useId()
  const nav = useRef<HTMLElement>(null)
  const guide = currentSlug ? guideBySlug(currentSlug) : undefined
  const current = guide ? { slug: guide.slug, topic: guide.topic } : undefined
  const menu = useSyncExternalStore(subscribeTopicMenu, topicMenuSnapshot, topicMenuServerSnapshot)
  const foldable = !home && current !== undefined

  // The phone menu opens scrolled to the current page, before it paints, so the reader sees where they
  // are. When the reader closed that page's section, it scrolls to the section's heading instead.
  useLayoutEffect(() => {
    if (variant !== 'panel') return
    const link = nav.current?.querySelector<HTMLElement>('[aria-current="page"]')
    const target = link?.closest('details:not([open])')?.querySelector<HTMLElement>('summary') ?? link
    target?.scrollIntoView?.({ block: 'nearest' })
  }, [variant])

  // A tap on a summary before hydration opens or closes the section with no React listener to hear it.
  // After hydration, each section that differs from what was rendered (`data-open`) is kept as the
  // reader's choice.
  useEffect(() => {
    const here = currentSlug ? guideBySlug(currentSlug) : undefined
    for (const details of nav.current?.querySelectorAll<HTMLDetailsElement>('details[data-topic]') ?? []) {
      if (details.open !== (details.dataset.open === 'true')) {
        setTopicOpen(details.dataset.topic as TopicId, details.open, here && { slug: here.slug, topic: here.topic })
      }
    }
  }, [currentSlug])

  return (
    <nav ref={nav} aria-label="Help topics" className="text-[14.5px] touch:text-[15.5px]">
      <a
        href={site.links.help}
        aria-current={home ? 'page' : undefined}
        className={cn('flex items-center font-medium', rowHeight(variant), home ? 'text-ink' : 'text-muted hover:text-ink')}
      >
        Help Centre home
      </a>
      <ul className={cn(foldable ? 'mt-3 space-y-1' : 'mt-5 space-y-6')}>
        {helpTopics.map((topic) => {
          const headingId = `${id}-${topic.id}`
          // The unfolded home menu leaves out the pages of split guides: each main page lists its own.
          const list = <TopicGuides topic={topic} headingId={headingId} currentSlug={currentSlug} variant={variant} showPages={foldable} />
          if (!foldable) {
            return (
              <li key={topic.id}>
                <p id={headingId} className="font-semibold text-ink">
                  {topic.title}
                </p>
                <div className="mt-1.5">{list}</div>
              </li>
            )
          }
          const open = isTopicOpen(menu, topic.id, current)
          return (
            <li key={topic.id}>
              <TopicSection
                topic={topic.id}
                title={topic.title}
                headingId={headingId}
                open={open}
                // A closed section holding the current page is marked, so the page is never "nowhere".
                marked={topic.id === current?.topic && !open}
                variant={variant}
                onToggle={(next) => {
                  // The toggle event also fires when React sets `open` itself: only a change made in the
                  // browser (the reader pressing the summary) is a choice to keep.
                  if (next !== open) setTopicOpen(topic.id, next, current)
                }}
              >
                {list}
              </TopicSection>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}

function TopicSection({
  topic,
  title,
  headingId,
  open,
  marked,
  variant,
  onToggle,
  children,
}: {
  topic: TopicId
  title: string
  headingId: string
  open: boolean
  marked: boolean
  variant: MenuVariant
  onToggle: (open: boolean) => void
  children: ReactNode
}) {
  return (
    <details
      open={open}
      onToggle={(event) => onToggle(event.currentTarget.open)}
      className="group/topic"
      data-topic={topic}
      data-open={open ? 'true' : 'false'}
    >
      <summary
        className={cn(
          '-mx-2 flex cursor-pointer list-none items-center gap-2 rounded-md px-2 py-1 font-semibold text-ink [&::-webkit-details-marker]:hidden',
          rowHeight(variant),
          marked ? 'bg-ink/[0.06]' : 'hover:bg-ink/[0.04]',
        )}
      >
        <span id={headingId} className="min-w-0 flex-1">
          {title}
        </span>
        <ChevronRight
          aria-hidden="true"
          className="size-4 shrink-0 text-muted group-open/topic:rotate-90 motion-safe:transition-transform motion-safe:duration-200 motion-safe:ease-out"
        />
      </summary>
      <div className="mb-3 mt-1">{children}</div>
    </details>
  )
}

function TopicGuides({
  topic,
  headingId,
  currentSlug,
  variant,
  showPages,
}: {
  topic: HelpTopic
  headingId: string
  currentSlug?: string
  variant: MenuVariant
  showPages: boolean
}) {
  return (
    <ul aria-labelledby={headingId} className="border-l border-line">
      {mainGuidesInTopic(topic.id).map((guide) => {
        const pages = showPages ? childGuides(guide.slug) : []
        return (
          <li key={guide.slug}>
            <MenuLink guide={guide} current={guide.slug === currentSlug} variant={variant} />
            {pages.length > 0 && (
              <ul aria-label={`${guideLabel(guide)}: pages`} className="mb-1">
                {pages.map((page) => (
                  <li key={page.slug}>
                    <MenuLink guide={page} current={page.slug === currentSlug} variant={variant} nested />
                  </li>
                ))}
              </ul>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function MenuLink({
  guide,
  current,
  variant,
  nested = false,
}: {
  guide: HelpGuide
  current: boolean
  variant: MenuVariant
  nested?: boolean
}) {
  return (
    <a
      href={helpHref(guide.slug)}
      aria-current={current ? 'page' : undefined}
      className={cn(
        '-ml-px flex items-center border-l-2 py-1.5 leading-snug',
        rowHeight(variant),
        nested ? 'pl-7 text-[14px] touch:text-[15px]' : 'pl-3.5',
        current ? 'border-accent font-semibold text-ink' : 'border-transparent text-muted hover:border-ink/25 hover:text-ink',
      )}
    >
      {guideLabel(guide)}
    </a>
  )
}
