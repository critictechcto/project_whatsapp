import type { ReactNode } from 'react'
import { Container } from '../../../components/ui/Container'
import { Logo } from '../../../components/ui/Logo'
import { legalReady, sectionHref, site, telHref, whatsappHref } from '../../../config/site'
import { cn } from '../../../lib/cn'

type FooterLink = { label: string; href: string }

function footerColumns(): { title: string; links: FooterLink[] }[] {
  const company: FooterLink[] = [
    { label: 'Contact sales', href: `${site.links.contact}#sales` },
    { label: 'Support', href: `${site.links.contact}#support` },
  ]
  // The legal pages link only once their details are filled in (see `site.legal`).
  if (legalReady) {
    company.push(
      { label: 'Privacy policy', href: site.links.privacy },
      { label: 'Terms of service', href: site.links.terms },
    )
  }

  return [
    {
      title: 'Product',
      links: [
        { label: 'Features', href: sectionHref('product') },
        { label: 'How it works', href: sectionHref('how-it-works') },
        { label: 'Pricing', href: sectionHref('pricing') },
        { label: 'Use cases', href: sectionHref('use-cases') },
      ],
    },
    {
      title: 'Resources',
      links: [
        { label: 'WhatsApp API pricing calculator', href: site.links.pricingCalculator },
        { label: 'WhatsApp rules', href: sectionHref('rules') },
        { label: 'Setup checklist', href: site.links.setupChecklist },
        { label: 'Help Centre', href: site.links.help },
        { label: 'Setup requirements', href: sectionHref('requirements') },
        { label: 'Developer API (soon)', href: sectionHref('developers') },
        { label: 'FAQ', href: sectionHref('faq') },
      ],
    },
    { title: 'Company', links: company },
  ]
}

const identityLink =
  'underline decoration-line underline-offset-[3px] hover:text-accent-2 hover:decoration-accent-2 touch:inline-flex touch:min-h-11 touch:items-center'

/** Who operates the site, from `site.legal`; phone and GSTIN appear only once they are set. */
function CompanyIdentity() {
  const { entityName, registeredAddress, phone, gstin } = site.legal

  return (
    <address className="mt-10 max-w-2xl text-[13px] not-italic leading-relaxed text-muted">
      <p>
        {site.name} is operated by {entityName}
      </p>
      <p>{registeredAddress}</p>
      {phone && (
        <p className="flex flex-wrap gap-x-4 md:mt-1">
          <a href={telHref(phone)} className={identityLink}>
            {phone}
          </a>
          <a href={whatsappHref(phone)} target="_blank" rel="noopener noreferrer" className={identityLink}>
            Chat on WhatsApp
          </a>
        </p>
      )}
      {gstin && <p className="md:mt-1">GSTIN: {gstin}</p>}
    </address>
  )
}

/** The usual page width, or the given one (a plain wrapper, so the two widths never compete). */
function FooterWidth({ className, children }: { className?: string; children: ReactNode }) {
  if (!className) return <Container className="py-14 max-md:py-12">{children}</Container>
  return <div className={cn(className, 'py-14 max-md:py-12')}>{children}</div>
}

/**
 * The site footer. `containerClassName` replaces the usual page width, so pages with a wider layout
 * (the help centre) line the footer up with their own columns.
 */
export function Footer({ containerClassName }: { containerClassName?: string } = {}) {
  const year = new Date().getFullYear()

  return (
    <footer className="border-t border-line bg-paper-2/60">
      <FooterWidth className={containerClassName}>
        <div className="grid gap-10 md:grid-cols-12">
          <div className="md:col-span-5">
            <Logo />
            <p className="mt-4 max-w-sm text-[14.5px] leading-relaxed text-muted">
              WhatsApp campaigns, reminders and a shared inbox for Indian businesses — built on the official WhatsApp
              Business Platform.
            </p>
          </div>
          <nav aria-label="Footer" className="grid grid-cols-2 gap-8 sm:grid-cols-3 md:col-span-7">
            {footerColumns().map((column) => (
              <div key={column.title}>
                <h2 className="font-mono text-[11px] uppercase tracking-[0.14em] text-muted touch:text-[12px]">
                  {column.title}
                </h2>
                {/* On touch each link is a full 44 px row, so there is no extra spacing between them. */}
                <ul className="mt-4 space-y-2.5 text-[14.5px] touch:mt-2 touch:space-y-0">
                  {column.links.map((link) => (
                    <li key={link.label}>
                      <a href={link.href} className="hover:text-accent-2 touch:flex touch:min-h-11 touch:items-center md:pointer-coarse:py-1.5">
                        {link.label}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </nav>
        </div>

        {legalReady && <CompanyIdentity />}

        <div className="mt-12 flex flex-col gap-3 border-t border-line pt-6 text-[13px] text-muted md:flex-row md:justify-between">
          {/* The prerender bakes in the build year; a year change before the next deploy must not fail hydration. */}
          <p suppressHydrationWarning>
            © {year} {site.name}. All rights reserved.
          </p>
          <p className="max-w-xl md:text-right">
            WhatsApp is a trademark of Meta Platforms, Inc. {site.name} is an independent product and is not affiliated
            with or endorsed by Meta.
          </p>
        </div>
      </FooterWidth>
    </footer>
  )
}
