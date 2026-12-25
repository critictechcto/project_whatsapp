import { use, type ReactNode } from 'react'
import { helpHref } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { guideBySlug } from '../registry'
import { CurrentGuide } from './context'

/**
 * A section of a guide. Its title and anchor come from the guide's `headings` in the registry, the
 * same list "On this page" and search use, so they can never disagree.
 */
export function GuideSection({ id, children }: { id: string; children: ReactNode }) {
  const guide = use(CurrentGuide)
  const heading = guide?.headings.find((item) => item.id === id)
  if (!heading) throw new Error(`help: ${guide?.slug ?? 'no guide'} has no heading "${id}" in the registry`)
  return (
    <section aria-labelledby={id} className="mt-14 first:mt-0">
      <h2
        id={id}
        className="scroll-mt-24 font-display text-[1.5rem] font-semibold leading-tight tracking-[-0.02em] text-ink text-balance md:text-[1.7rem]"
      >
        {heading.title}
      </h2>
      <div className="mt-4 space-y-5">{children}</div>
    </section>
  )
}

/** The body text of a guide: about 70 characters a line, generous line height. */
export function GuideBody({ children }: { children: ReactNode }) {
  return <div className="text-[16.5px] leading-[1.7] text-ink-2 md:text-[17px] [&_p]:text-pretty">{children}</div>
}

/** The exact name of a button, field or screen, as the product shows it. */
export function Ui({ children }: { children: ReactNode }) {
  return <strong className="font-semibold text-ink">{children}</strong>
}

export const textLink =
  'font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2'

export function TextLink({ href, children, external }: { href: string; children: ReactNode; external?: boolean }) {
  return (
    <a href={href} className={textLink} {...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}>
      {children}
    </a>
  )
}

/** A link to another guide (and optionally one of its headings); the text defaults to the guide's title. */
export function GuideLink({ slug, hash, children }: { slug: string; hash?: string; children?: ReactNode }) {
  const guide = guideBySlug(slug)
  if (!guide) throw new Error(`help: link to unknown guide "${slug}"`)
  return <TextLink href={helpHref(slug, hash)}>{children ?? guide.title}</TextLink>
}

export function List({ children, ordered = false }: { children: ReactNode; ordered?: boolean }) {
  const Tag = ordered ? 'ol' : 'ul'
  return (
    <Tag
      className={cn(
        'space-y-2 pl-5',
        ordered
          ? 'list-decimal marker:font-medium marker:text-muted'
          : '[&>li]:relative [&>li]:before:absolute [&>li]:before:-left-4 [&>li]:before:top-[0.85em] [&>li]:before:h-px [&>li]:before:w-2 [&>li]:before:bg-accent',
      )}
    >
      {children}
    </Tag>
  )
}

/** One problem and its fix, under "If something doesn't work". */
export function Problem({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div>
      <h3 className="font-display text-[1.1rem] font-semibold leading-snug tracking-[-0.01em] text-ink">{title}</h3>
      <div className="mt-1.5 space-y-3">{children}</div>
    </div>
  )
}

/** A list of words and what they mean. */
export function Terms({ children }: { children: ReactNode }) {
  return <dl className="divide-y divide-line-2 border-y border-line-2">{children}</dl>
}

export function Term({ name, also, children }: { name: string; also?: string; children: ReactNode }) {
  return (
    <div className="py-4">
      <dt className="font-semibold text-ink">
        {name}
        {also && <span className="font-normal text-muted"> ({also})</span>}
      </dt>
      <dd className="mt-1 space-y-2">{children}</dd>
    </div>
  )
}
