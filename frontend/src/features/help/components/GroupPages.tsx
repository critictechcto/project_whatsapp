import { use } from 'react'
import { helpHref } from '../../../config/site'
import { groupOf, movedTo, type HelpGuide } from '../registry'
import { CurrentGuide } from './context'

/**
 * The anchors that moved off the current guide to the page `to`, as empty targets. Placed next to a
 * link to that page, an old link such as `/help/developer-api/#send` lands beside it even without
 * JavaScript; with JavaScript, HelpLayout forwards it to the new page.
 */
export function MovedTargets({ to }: { to: string }) {
  const guide = use(CurrentGuide)
  if (!guide) return null
  return movedTo(guide, to).map((id) => <span key={id} id={id} aria-hidden="true" className="block scroll-mt-24" />)
}

/**
 * The other pages of the current guide's group, in reading order, each with its description: on a
 * split guide's main page, the list of its pages. It holds the targets of the anchors that moved to
 * each page (`MovedTargets`).
 */
export function GroupPages() {
  const guide = use(CurrentGuide)
  if (!guide) throw new Error('help: GroupPages outside a guide')
  const pages = groupOf(guide).filter((page) => page.slug !== guide.slug)
  return (
    <ol className="divide-y divide-line-2 border-y border-line-2">
      {pages.map((page, index) => (
        <GroupPage key={page.slug} page={page} number={index + 1} />
      ))}
    </ol>
  )
}

function GroupPage({ page, number }: { page: HelpGuide; number: number }) {
  return (
    <li className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 py-4">
      <span aria-hidden="true" className="pt-px font-mono text-[14px] text-muted">
        {number}.
      </span>
      <div className="min-w-0">
        <MovedTargets to={page.slug} />
        <a
          href={helpHref(page.slug)}
          className="font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2 touch:inline-flex touch:min-h-11 touch:items-center"
        >
          {page.title}
        </a>
        <p className="mt-1 text-[15.5px] leading-[1.6] text-ink-2">{page.description}</p>
      </div>
    </li>
  )
}
