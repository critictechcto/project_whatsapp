import { useSyncExternalStore } from 'react'
import { navItems, navSections, sectionOf } from '../registry'
import type { NavSection } from '../registry/types'

/**
 * Which sidebar sections are open. Shared by the sidebar and the drawer copy, remembered in this
 * browser's localStorage (a per-viewer convenience: the sidebar works the same without storage,
 * which can be missing or throw in a private window). The tour can also reveal a section for the
 * step it is on without changing what is remembered.
 */
export const NAV_SECTIONS_STORAGE_KEY = 'upchatz.navGroups'

type Expanded = Partial<Record<NavSection, boolean>>
type State = {
  /** The stored string this state was read from or last wrote, to notice outside changes. */
  raw: string | null
  expanded: Expanded
  /** A section the tour opened for its current step; not remembered. */
  revealed: NavSection | null
}

const sectionIds = new Set<string>(navSections.map((section) => section.id))
const listeners = new Set<() => void>()
let state: State | null = null

function readRaw(): string | null {
  try {
    return window.localStorage.getItem(NAV_SECTIONS_STORAGE_KEY)
  } catch {
    return null
  }
}

function parse(raw: string | null): Expanded {
  if (!raw) return {}
  try {
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object') return {}
    const expanded: Expanded = {}
    for (const [id, open] of Object.entries(value)) {
      if (sectionIds.has(id) && typeof open === 'boolean') expanded[id as NavSection] = open
    }
    return expanded
  } catch {
    return {}
  }
}

function snapshot(): State {
  // While nothing is mounted, pick up storage changes (another sign-in, or cleared site data).
  // Mounted, the snapshot only changes through the setters below, so it stays stable per render.
  if (!state || (listeners.size === 0 && readRaw() !== state.raw)) {
    const raw = readRaw()
    state = { raw, expanded: parse(raw), revealed: null }
  }
  return state
}

function update(next: State) {
  state = next
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useNavSections(): State {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

/** Opens or closes a section and remembers it. */
export function setNavSectionOpen(id: NavSection, open: boolean) {
  const current = snapshot()
  if (current.expanded[id] === open) return
  const expanded = { ...current.expanded, [id]: open }
  let raw = current.raw
  try {
    const value = JSON.stringify(expanded)
    window.localStorage.setItem(NAV_SECTIONS_STORAGE_KEY, value)
    raw = value
  } catch {
    // Storage unavailable: the choice lasts for this page load only.
  }
  update({ ...current, raw, expanded })
}

/** Forgets the in-memory state (tests); the next read starts again from storage. */
export function resetNavSections() {
  state = null
}

/** Shows the section holding a nav item (for the tour) without remembering it; null hides it again. */
export function revealNavItem(itemId: string | null) {
  const item = itemId ? navItems.find((candidate) => candidate.id === itemId) : undefined
  const revealed = (item && sectionOf(item)) ?? null
  const current = snapshot()
  if (current.revealed !== revealed) update({ ...current, revealed })
}
