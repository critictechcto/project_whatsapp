import { useEffect, useState } from 'react'
import { Menu, X } from 'lucide-react'
import { Button } from '../../../components/ui/Button'
import { MagneticButton } from '../../../components/ui/MagneticButton'
import { Container } from '../../../components/ui/Container'
import { Logo } from '../../../components/ui/Logo'
import { isLandingPath, isPricingCalculatorPath, sectionHref, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { TRIAL_CTA } from '../lib/trialCopy'

type NavLink = (typeof site.nav)[number]
const isPageLink = (item: NavLink): item is Extract<NavLink, { href: string }> => 'href' in item
const navHref = (item: NavLink) => (isPageLink(item) ? item.href : sectionHref(item.id))
// Scroll spy covers landing sections only; a page link is current while that page is open.
const navIds: string[] = site.nav.filter((item) => !isPageLink(item)).map((item) => item.id)
const pageCurrent = (item: NavLink) => isPageLink(item) && item.id === 'pricing-calculator' && isPricingCalculatorPath()

/**
 * The id of the nav section crossing a band just above the middle of the viewport, or null. Observes
 * only when `enabled` (the landing page). State changes only when the active section changes, so
 * scrolling does not re-render the navbar.
 */
function useActiveSection(enabled: boolean) {
  const [active, setActive] = useState<string | null>(null)

  useEffect(() => {
    if (!enabled || typeof IntersectionObserver === 'undefined') return
    const sections = navIds
      .map((id) => document.getElementById(id))
      .filter((element): element is HTMLElement => element !== null)
    if (sections.length === 0) return

    const visible = new Set<string>()
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) visible.add(entry.target.id)
          else visible.delete(entry.target.id)
        }
        setActive(navIds.find((id) => visible.has(id)) ?? null)
      },
      { rootMargin: '-40% 0px -55% 0px' },
    )
    sections.forEach((section) => observer.observe(section))
    return () => observer.disconnect()
  }, [enabled])

  return active
}

export function Navbar() {
  const [open, setOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const onLanding = isLandingPath()
  const active = useActiveSection(onLanding)

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  return (
    <header
      className={cn(
        'sticky top-0 z-50 border-b transition-colors',
        scrolled || open ? 'border-line bg-paper/90 backdrop-blur-md' : 'border-transparent bg-paper',
      )}
    >
      <Container className="flex h-16 items-center justify-between gap-6">
        <a
          href={onLanding ? '#top' : import.meta.env.BASE_URL}
          aria-label={`${site.name} home`}
          className="max-lg:flex max-lg:py-2 touch:flex touch:py-2"
        >
          <Logo />
        </a>

        <nav aria-label="Primary" className="hidden lg:block">
          {/* Tighter below 1280 px, so all seven items fit on one line at 1024 px. */}
          <ul className="flex items-center gap-5 xl:gap-7">
            {site.nav.map((item) => {
              const current = active === item.id || pageCurrent(item)
              return (
                <li key={item.id}>
                  <a
                    href={navHref(item)}
                    aria-current={current ? (isPageLink(item) ? 'page' : 'true') : undefined}
                    className={cn(
                      'relative whitespace-nowrap text-[14px] transition-colors hover:text-ink',
                      // On touch an invisible layer makes each link a 44 px target; it reaches 10 px each side, within the gap.
                      "touch:before:absolute touch:before:-inset-x-2.5 touch:before:-inset-y-3.5 touch:before:content-['']",
                      current
                        ? 'text-ink after:absolute after:inset-x-0 after:-bottom-1.5 after:h-px after:bg-accent'
                        : 'text-muted',
                    )}
                  >
                    {item.label}
                  </a>
                </li>
              )
            })}
          </ul>
        </nav>

        <div className="hidden items-center gap-2 lg:flex">
          <Button href={site.links.login} variant="ghost" size="sm">
            Log in
          </Button>
          <MagneticButton href={site.links.signup} size="sm" max={6}>
            {TRIAL_CTA}
          </MagneticButton>
        </div>

        <button
          type="button"
          className="-mr-0.5 grid size-11 place-items-center rounded-md hover:bg-ink/5 lg:hidden"
          aria-expanded={open}
          aria-controls="mobile-nav"
          aria-label={open ? 'Close menu' : 'Open menu'}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
      </Container>

      {open && (
        <div id="mobile-nav" className="menu-down border-t border-line lg:hidden">
          <Container className="pb-5 pt-2">
            <nav aria-label="Mobile">
              <ul>
                {site.nav.map((item) => (
                  <li key={item.id} className="border-b border-line-2">
                    <a
                      href={navHref(item)}
                      aria-current={active === item.id ? 'true' : pageCurrent(item) ? 'page' : undefined}
                      onClick={() => setOpen(false)}
                      className={cn('block py-3.5 text-[16px]', active === item.id && 'text-accent-2')}
                    >
                      {item.label}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
            <div className="mt-5 grid grid-cols-2 gap-2">
              <Button href={site.links.login} variant="secondary">
                Log in
              </Button>
              <Button href={site.links.signup}>{TRIAL_CTA}</Button>
            </div>
          </Container>
        </div>
      )}
    </header>
  )
}
