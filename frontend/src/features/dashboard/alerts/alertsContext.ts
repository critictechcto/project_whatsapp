import { createContext, useContext, useMemo, useSyncExternalStore } from 'react'
import { useWorkspace } from '../../../lib/workspace'
import { useMe } from '../auth/session'
import { useSubscription } from '../billing/queries'
import { sendBlockReason } from '../billing/trial'
import { visibleNavItems } from '../registry'
import { isEmailReminderDismissed } from '../shell/emailReminder'
import { useWorkspaceAlerts, type WorkspaceAlert } from './api'
import { isBannerAlert, unhideableKinds } from './copy'
import { combineMarks, navMarks, type NavMark } from './marks'

/** Opens the alerts list from anywhere in the shell (the banner, the sidebar, the phone menu). */
export const AlertsPanelContext = createContext<{ open: () => void } | null>(null)

export function useAlertsPanel() {
  return useContext(AlertsPanelContext)
}

const EMPTY: readonly WorkspaceAlert[] = []

/**
 * The workspace's alerts, most important first (empty while loading or on an error). Alerts the
 * shell already knows to be over are dropped at once, before the next refetch: the trial or plan
 * gate once the subscription can send, and the email step once the email is confirmed.
 */
export function useAlertList(): readonly WorkspaceAlert[] {
  const alerts = useWorkspaceAlerts().data?.alerts ?? EMPTY
  const subscription = useSubscription().data
  const verified = Boolean(useMe().data?.email_verified_at)
  const block = sendBlockReason(subscription)
  return useMemo(
    () =>
      alerts.filter((alert) => {
        if (alert.kind === 'email_not_verified') return !verified
        if (subscription && alert.kind === 'trial_not_started') return block === 'trial_required'
        if (subscription && alert.kind === 'plan_ended') return block === 'plan_ended'
        return true
      }),
    [alerts, verified, subscription, block],
  )
}

/** Marks per nav item id, for the items this member can see. */
export function useNavMarks(): Map<string, NavMark> {
  const { role } = useWorkspace()
  const alerts = useAlertList()
  return useMemo(() => navMarks(alerts, new Set(visibleNavItems(role).map((item) => item.id))), [alerts, role])
}

/** One mark for everything in the nav: shown on the phone menu button. */
export function useMenuMark(): NavMark | undefined {
  const marks = useNavMarks()
  return combineMarks(marks.values())
}

// --- Hiding the banner for this browser session ---------------------------------------------------

/**
 * sessionStorage key: alert keys whose banner the member hid, per workspace. Only the banner hides;
 * the nav marks and the list stay, and a new alert brings the banner back.
 */
export const ALERTS_HIDDEN_KEY = 'upchatz.alertsHidden'

type Hidden = Record<string, string[]>
const listeners = new Set<() => void>()
let cache: { raw: string | null; value: Hidden } | null = null

function readRaw(): string | null {
  try {
    return window.sessionStorage.getItem(ALERTS_HIDDEN_KEY)
  } catch {
    return null
  }
}

function snapshot(): Hidden {
  const raw = readRaw()
  if (!cache || cache.raw !== raw) {
    let value: Hidden = {}
    try {
      const parsed: unknown = raw ? JSON.parse(raw) : {}
      if (parsed && typeof parsed === 'object') value = parsed as Hidden
    } catch {
      value = {}
    }
    cache = { raw, value }
  }
  return cache.value
}

let memoryOnly: Hidden | null = null

function current(): Hidden {
  return memoryOnly ?? snapshot()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Hides the banner for these alert keys until the browser session ends. */
export function hideBannerAlerts(workspaceId: string, keys: readonly string[]) {
  const next = { ...current(), [workspaceId]: [...new Set([...(current()[workspaceId] ?? []), ...keys])] }
  try {
    window.sessionStorage.setItem(ALERTS_HIDDEN_KEY, JSON.stringify(next))
    memoryOnly = null
  } catch {
    memoryOnly = next // storage unavailable: hidden until the page reloads
  }
  for (const listener of listeners) listener()
}

/** Forgets hidden banners kept in memory (tests). */
export function resetHiddenBanners() {
  memoryOnly = null
  cache = null
}

function useHiddenKeys(workspaceId: string): ReadonlySet<string> {
  const hidden = useSyncExternalStore(subscribe, current, current)
  return useMemo(() => new Set(hidden[workspaceId] ?? []), [hidden, workspaceId])
}

/** The alerts the banner may show (urgent ones and setup steps that need attention), minus hidden ones. */
export function useBannerAlerts(): { shown: readonly WorkspaceAlert[]; all: readonly WorkspaceAlert[] } {
  const { workspaceId } = useWorkspace()
  const alerts = useAlertList()
  const hidden = useHiddenKeys(workspaceId)
  const userId = useMe().data?.id
  const shown = useMemo(
    () =>
      alerts.filter(
        (alert) =>
          isBannerAlert(alert) &&
          // The trial and plan gates stop everything: hiding never applies to them.
          (unhideableKinds.has(alert.kind) || !hidden.has(alert.key)) &&
          // The email reminder keeps its own "dismiss for this session" (shell/EmailVerificationBanner).
          !(alert.kind === 'email_not_verified' && userId && isEmailReminderDismissed(userId)),
      ),
    [alerts, hidden, userId],
  )
  return { shown, all: alerts }
}
