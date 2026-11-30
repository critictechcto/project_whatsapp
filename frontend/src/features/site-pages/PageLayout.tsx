import { useEffect, type ReactNode } from 'react'
import { useDocumentMeta } from './useDocumentMeta'
import { Container } from '../../components/ui/Container'
import { Footer } from '../landing/sections/Footer'
import { Navbar } from '../landing/sections/Navbar'

type PageLayoutProps = {
  /** Document title, without the brand suffix. */
  title: string
  description: string
  eyebrow: string
  heading: string
  lead?: ReactNode
  /** Rendered between the heading and the body, e.g. the legal details panel. */
  aside?: ReactNode
  /** Adds `<meta name="robots" content="noindex">` while the page is mounted. */
  noindex?: boolean
  /** Path on the site domain (e.g. `privacy/`) for the canonical link and og:url; omitted on the 404 page. */
  canonicalPath?: string
  children: ReactNode
}

/** The page loads after a full navigation: start at the top, or at the linked section once it exists. */
function useInitialScroll() {
  useEffect(() => {
    const id = decodeURIComponent(window.location.hash.slice(1))
    const target = id ? document.getElementById(id) : null
    if (target) target.scrollIntoView()
    else if (window.scrollY > 0) window.scrollTo(0, 0)
  }, [])
}

export function PageLayout({
  title,
  description,
  eyebrow,
  heading,
  lead,
  aside,
  noindex = false,
  canonicalPath,
  children,
}: PageLayoutProps) {
  useDocumentMeta(title, description, noindex, canonicalPath)
  useInitialScroll()

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-ink focus:px-4 focus:py-2 focus:text-paper"
      >
        Skip to content
      </a>
      <Navbar />
      <main id="main">
        <Container className="py-16 md:py-24">
          <div className="max-w-[46rem]">
            <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-muted">{eyebrow}</p>
            <h1 className="mt-5 font-display text-[2.3rem] font-semibold leading-[1.05] tracking-[-0.03em] text-balance md:text-[3.1rem]">
              {heading}
            </h1>
            {lead && <p className="mt-5 text-[17px] leading-relaxed text-muted text-pretty">{lead}</p>}
            {aside && <div className="mt-8">{aside}</div>}
            <div className="mt-12">{children}</div>
          </div>
        </Container>
      </main>
      <Footer />
    </>
  )
}
