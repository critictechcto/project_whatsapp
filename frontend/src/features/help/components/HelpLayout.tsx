import { Menu, Search, X } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '../../../components/ui/Button'
import { Logo } from '../../../components/ui/Logo'
import { helpHref, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { Footer } from '../../landing/sections/Footer'
import { TRIAL_CTA } from '../../landing/lib/trialCopy'
import { useDocumentMeta } from '../../site-pages/useDocumentMeta'
import type { GuideHeading } from '../registry'
import { helpNavigation } from './context'
import { OnThisPage } from './OnThisPage'
import { SearchBox } from './SearchBox'
import { TopicMenu } from './TopicMenu'

/** The help centre's page width: wider than the marketing pages, for the three documentation columns. */
export const helpContainer = 'mx-auto w-full max-w-[1320px] px-5 md:px-8'

export type HelpPageMeta = {
  title: string
  description: string
  noindex: boolean
  /** e.g. `help/create-upchatz-account/`. */
  canonicalPath: string
}

/** The `#id` of the address, decoded; '' when there is none or it can't be decoded. */
function currentHash() {
  try {
    return decodeURIComponent(window.location.hash.slice(1))
  } catch {
    return ''
  }
}

/**
 * A full page load with `#heading` lands on it once the lazily loaded guide has rendered it. An anchor
 * that moved to another page (`moved`, from the registry) forwards there instead, on load and when the
 * hash changes. It runs in an effect, after hydration, so the prerendered markup never depends on it;
 * without JavaScript the old anchor still lands on its stub next to a link to the new page.
 */
function useHashTarget(moved: Record<string, string> | undefined) {
  useEffect(() => {
    const forward = () => {
      const id = currentHash()
      const target = id ? moved?.[id] : undefined
      if (!target) return false
      const [slug, hash] = target.split('#')
      helpNavigation.replace(helpHref(slug, hash || id))
      return true
    }
    if (!forward()) {
      const id = currentHash()
      const target = id ? document.getElementById(id) : null
      if (target && Math.abs(target.getBoundingClientRect().top) > 120) target.scrollIntoView()
    }
    window.addEventListener('hashchange', forward)
    return () => window.removeEventListener('hashchange', forward)
  }, [moved])
}

type Panel = 'menu' | 'search' | null

function HelpHeader({ currentSlug, home }: { currentSlug?: string; home: boolean }) {
  const [panel, setPanel] = useState<Panel>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const searchButton = useRef<HTMLButtonElement>(null)

  // Escape closes an open panel and gives the focus back to the button that opened it.
  useEffect(() => {
    if (!panel) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      const button = panel === 'menu' ? menuButton.current : searchButton.current
      setPanel(null)
      button?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [panel])

  const toggle = (next: Exclude<Panel, null>) => setPanel((current) => (current === next ? null : next))

  return (
    <header className="sticky top-0 z-50 border-b border-line bg-paper/95 backdrop-blur-md">
      <div className={cn(helpContainer, 'flex h-16 items-center gap-3')}>
        <div className="flex shrink-0 items-center gap-2.5">
          <a href={import.meta.env.BASE_URL} aria-label={`${site.name} home`} className="flex py-2">
            <Logo />
          </a>
          <span aria-hidden="true" className="h-5 w-px bg-line" />
          <a
            href={site.links.help}
            aria-current={home ? 'page' : undefined}
            className="flex min-h-11 items-center font-display text-[17px] font-semibold tracking-[-0.02em] text-ink-2 hover:text-ink"
          >
            Help
          </a>
        </div>

        {!home && (
          <div className="ml-8 hidden w-full max-w-[22rem] lg:block">
            <SearchBox />
          </div>
        )}

        <div className="ml-auto hidden shrink-0 items-center gap-2 lg:flex">
          <Button href={site.links.login} variant="ghost" size="sm">
            Log in
          </Button>
          <Button href={site.links.signup} size="sm">
            {TRIAL_CTA}
          </Button>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-1 lg:hidden">
          {!home && (
            <button
              ref={searchButton}
              type="button"
              aria-label={panel === 'search' ? 'Close search' : 'Search the guides'}
              aria-expanded={panel === 'search'}
              aria-controls="help-search-panel"
              onClick={() => toggle('search')}
              className="grid size-11 place-items-center rounded-md text-ink hover:bg-ink/5"
            >
              {panel === 'search' ? <X aria-hidden="true" className="size-5" /> : <Search aria-hidden="true" className="size-5" />}
            </button>
          )}
          <button
            ref={menuButton}
            type="button"
            aria-expanded={panel === 'menu'}
            aria-controls="help-menu-panel"
            onClick={() => toggle('menu')}
            className="-mr-1 flex min-h-11 items-center gap-2 rounded-md px-2.5 text-[15px] font-medium text-ink hover:bg-ink/5"
          >
            {panel === 'menu' ? <X aria-hidden="true" className="size-5" /> : <Menu aria-hidden="true" className="size-5" />}
            Menu
          </button>
        </div>
      </div>

      {panel === 'search' && (
        <div id="help-search-panel" className="border-t border-line lg:hidden">
          <div className={cn(helpContainer, 'py-3')}>
            <SearchBox autoFocus />
          </div>
        </div>
      )}
      {panel === 'menu' && (
        <div id="help-menu-panel" className="max-h-[calc(100dvh-4rem)] overflow-y-auto overscroll-contain border-t border-line lg:hidden">
          <div className={cn(helpContainer, 'pb-8 pt-5')}>
            <TopicMenu currentSlug={currentSlug} home={home} variant="panel" />
            <div className="mt-7 grid grid-cols-2 gap-2 border-t border-line pt-5">
              <Button href={site.links.login} variant="secondary">
                Log in
              </Button>
              <Button href={site.links.signup}>{TRIAL_CTA}</Button>
            </div>
          </div>
        </div>
      )}
    </header>
  )
}

type HelpLayoutProps = {
  meta: HelpPageMeta
  /** The open guide, marked in the menu. */
  currentSlug?: string
  /** Headings for "On this page" beside the guide on wide screens. */
  onThisPage?: GuideHeading[]
  /** The help home: one wide column, and search in the page instead of the header. */
  home?: boolean
  /** Anchors that moved off this page (the guide's `moved`), forwarded to their new page. */
  moved?: Record<string, string>
  children: ReactNode
}

/**
 * Frame of every help page: its own header (logo and "Help", search, Log in, Start your trial), the
 * topic menu on the left (behind "Menu" on phones), the page in the middle, "On this page" on the
 * right on wide screens, and the site footer.
 */
export function HelpLayout({ meta, currentSlug, onThisPage, home = false, moved, children }: HelpLayoutProps) {
  useDocumentMeta(meta.title, meta.description, meta.noindex, meta.canonicalPath)
  useHashTarget(moved)

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-ink focus:px-4 focus:py-2 focus:text-paper"
      >
        Skip to content
      </a>
      <HelpHeader currentSlug={currentSlug} home={home} />
      {home ? (
        <main id="main">{children}</main>
      ) : (
        <div
          className={cn(
            helpContainer,
            'lg:grid lg:grid-cols-[13.5rem_minmax(0,1fr)] lg:gap-x-12',
            onThisPage && 'xl:grid-cols-[13.5rem_minmax(0,1fr)_12.5rem]',
          )}
        >
          <div className="hidden lg:block">
            <div className="sticky top-16 max-h-[calc(100dvh-4rem)] overflow-y-auto py-10 pr-2">
              <TopicMenu currentSlug={currentSlug} />
            </div>
          </div>
          <main id="main" className="min-w-0 pb-16 pt-8 md:pt-12">
            {children}
          </main>
          {onThisPage && (
            <div className="hidden xl:block">
              <div className="sticky top-16 py-12">
                <OnThisPage headings={onThisPage} />
              </div>
            </div>
          )}
        </div>
      )}
      <Footer containerClassName={helpContainer} />
    </>
  )
}
