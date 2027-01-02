import { Mail, MessageCircle } from 'lucide-react'
import { helpHref, site, whatsappHref } from '../../../config/site'
import { guideLabel, groupMain, topicById, type HelpGuide } from '../registry'

const crumbLink =
  'underline decoration-line underline-offset-[3px] hover:text-ink hover:decoration-ink/40 touch:inline-flex touch:min-h-11 touch:items-center'

/**
 * "Help Centre / Get started" above a guide's title. The topic links to its list on the help home; a
 * page of a split guide also names its main page ("… / Grow and fix / Why a message failed").
 */
export function Breadcrumb({ guide }: { guide: HelpGuide }) {
  const topic = topicById(guide.topic)
  const main = groupMain(guide)
  return (
    <nav aria-label="Breadcrumb">
      <ol className="flex flex-wrap items-center gap-x-2 text-[14px] text-muted">
        <li>
          <a href={site.links.help} className={crumbLink}>
            Help Centre
          </a>
        </li>
        <li aria-hidden="true" className="text-line">
          /
        </li>
        <li>
          <a href={`${site.links.help}#${topic.id}`} className={crumbLink}>
            {topic.title}
          </a>
        </li>
        {main !== guide && (
          <>
            <li aria-hidden="true" className="text-line">
              /
            </li>
            <li>
              <a href={helpHref(main.slug)} className={crumbLink}>
                {guideLabel(main)}
              </a>
            </li>
          </>
        )}
      </ol>
    </nav>
  )
}

/** "Still stuck? Contact us": WhatsApp (when the business phone is set) and email, from config/site.ts. */
export function StillStuck() {
  const phone = site.legal.phone
  return (
    <section aria-labelledby="still-stuck" className="border-t border-line pt-8">
      <h2 id="still-stuck" className="font-display text-[1.3rem] font-semibold tracking-[-0.015em] text-ink">
        Still stuck? Contact us
      </h2>
      <p className="mt-2 text-[16px] leading-[1.65] text-ink-2">
        Tell us which guide and step you are on, and what you see on your screen.
      </p>
      <ul className="mt-4 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:gap-x-6">
        {phone && (
          <li>
            <a
              href={whatsappHref(phone)}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 items-center gap-2 font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2"
            >
              <MessageCircle aria-hidden="true" className="size-4" />
              WhatsApp us at {phone}
            </a>
          </li>
        )}
        <li>
          <a
            href={`mailto:${site.email.support}`}
            className="inline-flex min-h-11 items-center gap-2 font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2"
          >
            <Mail aria-hidden="true" className="size-4" />
            Email {site.email.support}
          </a>
        </li>
      </ul>
    </section>
  )
}

/** Previous and Next guides in the registry's reading order, where a split guide's pages follow each other. */
export function PrevNext({ previous, next }: { previous: HelpGuide | null; next: HelpGuide | null }) {
  if (!previous && !next) return null
  return (
    <nav aria-label="Previous and next guides" className="grid gap-3 border-t border-line pt-6 sm:grid-cols-2">
      {previous ? (
        <a href={helpHref(previous.slug)} rel="prev" className="group flex min-h-11 flex-col py-1">
          <span className="text-[14px] text-muted">Previous</span>
          <span className="mt-0.5 font-medium text-ink underline decoration-transparent underline-offset-[3px] group-hover:decoration-ink/40">
            {guideLabel(previous)}
          </span>
        </a>
      ) : (
        <span className="max-sm:hidden" />
      )}
      {next && (
        <a href={helpHref(next.slug)} rel="next" className="group flex min-h-11 flex-col py-1 sm:items-end sm:text-right">
          <span className="text-[14px] text-muted">Next</span>
          <span className="mt-0.5 font-medium text-ink underline decoration-transparent underline-offset-[3px] group-hover:decoration-ink/40">
            {guideLabel(next)}
          </span>
        </a>
      )}
    </nav>
  )
}
