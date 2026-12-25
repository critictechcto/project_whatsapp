import { ChevronDown } from 'lucide-react'
import type { GuideHeading } from '../registry'

function HeadingLinks({ headings }: { headings: GuideHeading[] }) {
  return (
    <ul className="space-y-0.5">
      {headings.map((heading) => (
        <li key={heading.id}>
          <a
            href={`#${heading.id}`}
            className="flex min-h-8 items-center py-1 leading-snug text-muted hover:text-ink touch:min-h-11"
          >
            {heading.title}
          </a>
        </li>
      ))}
    </ul>
  )
}

/** The guide's sections, beside it on wide screens. */
export function OnThisPage({ headings }: { headings: GuideHeading[] }) {
  return (
    <nav aria-labelledby="on-this-page-title" className="text-[14px]">
      <p id="on-this-page-title" className="mb-2 font-semibold text-ink">
        On this page
      </p>
      <HeadingLinks headings={headings} />
    </nav>
  )
}

/**
 * The same links folded away at the top of the guide, on phones and narrower screens. A native
 * disclosure: it opens before the page has hydrated, and needs no script.
 */
export function OnThisPageFoldOut({ headings, className }: { headings: GuideHeading[]; className?: string }) {
  return (
    <details className={`group rounded-md border border-line bg-card ${className ?? ''}`}>
      <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 px-4 text-[15px] font-semibold text-ink [&::-webkit-details-marker]:hidden">
        On this page
        <ChevronDown aria-hidden="true" className="size-4 text-muted transition-transform group-open:rotate-180 motion-reduce:transition-none" />
      </summary>
      <nav aria-label="On this page" className="border-t border-line-2 px-4 pb-2 pt-1 text-[15px]">
        <HeadingLinks headings={headings} />
      </nav>
    </details>
  )
}
