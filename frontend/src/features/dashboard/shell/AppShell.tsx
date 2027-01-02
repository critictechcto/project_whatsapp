import { useCallback, useId, useState, type ReactNode } from 'react'
import { Menu } from 'lucide-react'
import { Drawer } from '../../../components/app'
import { Logo } from '../../../components/ui/Logo'
import { cn } from '../../../lib/cn'
import { site } from '../../../config/site'
import { useWorkspace } from '../../../lib/workspace'
import { AlertBanner } from '../alerts/AlertBanner'
import { AlertIcon } from '../alerts/AlertIcon'
import { useMenuMark } from '../alerts/alertsContext'
import { AlertsProvider } from '../alerts/AlertsProvider'
import { markDescription } from '../alerts/marks'
import { AlertsButton } from '../alerts/ShellAlertControls'
import { TrialBanner, TrialCheckoutProvider } from '../billing/TrialGate'
import { OnboardingGate } from '../onboarding/OnboardingGate'
import { TourProvider } from '../onboarding/tour/TourProvider'
import { EmailVerificationBanner } from './EmailVerificationBanner'
import { RouteProgress } from './RouteProgress'
import { SidebarNav } from './SidebarNav'
import { useSlowNavigation } from './useSlowNavigation'
import { UserMenu } from './UserMenu'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'

/**
 * Workspace switcher on top, the nav in the middle (scrolls on its own when it is taller than the
 * space left), the account menu pinned at the bottom so it is always on screen. The parent gives
 * it a definite height (`flex-1 min-h-0` in the sidebar, `h-full` in the drawer).
 */
function SidebarContent({ onNavigate, className }: { onNavigate?: () => void; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-3', className)}>
      <div className="flex shrink-0 flex-col gap-2">
        <WorkspaceSwitcher onNavigate={onNavigate} />
        <AlertsButton onOpen={onNavigate} />
      </div>
      {/* Padding inside the scroller keeps focus outlines from being clipped. */}
      <div className="-mx-1 min-h-0 flex-1 overflow-y-auto overscroll-contain px-1 py-0.5">
        <SidebarNav onNavigate={onNavigate} />
      </div>
      <div className="shrink-0 border-t border-line-2 pt-2">
        <UserMenu />
      </div>
    </div>
  )
}

/** Responsive shell: fixed sidebar on large screens, top bar + drawer below. */
export function AppShell({ children }: { children: ReactNode }) {
  return (
    <TourProvider>
      <TrialCheckoutProvider>
        <AlertsProvider>
          <ShellFrame>{children}</ShellFrame>
        </AlertsProvider>
      </TrialCheckoutProvider>
    </TourProvider>
  )
}

function ShellFrame({ children }: { children: ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const closeMenu = useCallback(() => setMenuOpen(false), [])
  const { workspace } = useWorkspace()
  const navigating = useSlowNavigation()
  const menuMark = useMenuMark()
  const menuMarkId = useId()

  return (
    // The demo banner sits above the shell: full height minus the banner, so short pages don't scroll.
    <div className="flex min-h-[calc(100dvh-var(--demo-banner-height,0px))] bg-paper">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[80] focus:rounded-md focus:bg-card focus:px-3 focus:py-2 focus:text-sm"
      >
        Skip to content
      </a>

      <RouteProgress />

      <aside className="hidden w-64 shrink-0 flex-col border-r border-line bg-paper px-3 py-4 lg:sticky lg:top-0 lg:flex lg:h-[calc(100dvh-var(--demo-banner-height,0px))]">
        <Logo className="mb-3 ml-2.5 mt-1" />
        <SidebarContent className="min-h-0 flex-1" />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-paper/95 px-4 backdrop-blur lg:hidden">
          <button
            type="button"
            onClick={() => setMenuOpen(true)}
            aria-label="Open navigation"
            aria-describedby={menuMark ? menuMarkId : undefined}
            className="touch-target relative grid size-9 place-items-center rounded-md text-ink hover:bg-ink/5"
          >
            <Menu className="size-5" aria-hidden="true" />
            {/* The nav's most serious alert mark, so a problem is seen with the menu closed. */}
            {menuMark && (
              <span
                aria-hidden="true"
                data-nav-mark={menuMark.level}
                className="absolute -right-1 -top-1 grid size-[18px] place-items-center rounded-full bg-card ring-1 ring-line"
              >
                <AlertIcon level={menuMark.level} className="size-3" />
              </span>
            )}
          </button>
          {menuMark && (
            <span id={menuMarkId} className="sr-only">
              {markDescription(menuMark)}
            </span>
          )}
          <span className="min-w-0 truncate text-sm font-medium text-ink">{workspace.name}</span>
        </header>

        <AlertBanner />
        <EmailVerificationBanner />
        <TrialBanner />

        <main
          id="main"
          tabIndex={-1}
          aria-busy={navigating || undefined}
          className={cn(
            'mx-auto w-full max-w-6xl flex-1 px-4 py-6 focus:outline-none sm:px-8 sm:py-8',
            navigating && 'page-leaving',
          )}
        >
          {children}
        </main>
      </div>

      <Drawer open={menuOpen} onOpenChange={setMenuOpen} side="left" width="max-w-72" title={site.name}>
        <SidebarContent className="h-full" onNavigate={closeMenu} />
      </Drawer>

      <OnboardingGate />
    </div>
  )
}
