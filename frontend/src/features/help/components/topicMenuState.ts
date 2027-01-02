import { helpTopics, type TopicId } from '../registry'

/** sessionStorage key: the help menu's topic sections the reader opened or closed during this visit. */
export const HELP_MENU_STORAGE_KEY = 'upchatz.helpMenu'

type Choices = Readonly<Partial<Record<TopicId, boolean>>>

export type TopicMenuState = {
  /** Sections the reader opened or closed, kept for the visit (sessionStorage, or memory when it's blocked). */
  saved: Choices
  /**
   * The reader's choice for the section of the page they're on, made on that page. Arriving on another
   * page opens its section again, whatever was saved for it.
   */
  page: { slug: string; open: boolean } | null
}

/** The prerender and hydration state: nothing chosen, so only the current page's section is open. */
const SERVER_STATE: TopicMenuState = { saved: {}, page: null }

const topicIds = new Set<string>(helpTopics.map((topic) => topic.id))
let state: TopicMenuState | null = null
const listeners = new Set<() => void>()

function readSaved(): Choices {
  try {
    const raw = window.sessionStorage.getItem(HELP_MENU_STORAGE_KEY)
    if (!raw) return {}
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(([id, open]) => topicIds.has(id) && typeof open === 'boolean'),
    ) as Choices
  } catch {
    // Storage blocked (private mode, a sandboxed frame) or a broken value: start with nothing saved.
    return {}
  }
}

function writeSaved(saved: Choices) {
  try {
    window.sessionStorage.setItem(HELP_MENU_STORAGE_KEY, JSON.stringify(saved))
  } catch {
    // Storage blocked: the choices stay in memory for this page.
  }
}

/** For useSyncExternalStore: the state in the browser, read from sessionStorage once. */
export function topicMenuSnapshot(): TopicMenuState {
  state ??= { saved: readSaved(), page: null }
  return state
}

/** For useSyncExternalStore: the same state on the server and while hydrating, so the markup matches. */
export function topicMenuServerSnapshot(): TopicMenuState {
  return SERVER_STATE
}

export function subscribeTopicMenu(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Whether a topic's section is open: the current page's section unless closed on this page, others as saved. */
export function isTopicOpen(menu: TopicMenuState, topic: TopicId, current: { slug: string; topic: TopicId } | undefined) {
  if (current && topic === current.topic) return menu.page?.slug === current.slug ? menu.page.open : true
  return menu.saved[topic] ?? false
}

/** The reader opened or closed a section (the menus on one page share it). */
export function setTopicOpen(topic: TopicId, open: boolean, current: { slug: string; topic: TopicId } | undefined) {
  const previous = topicMenuSnapshot()
  const saved = { ...previous.saved, [topic]: open }
  const page = current && topic === current.topic ? { slug: current.slug, open } : previous.page
  state = { saved, page }
  writeSaved(saved)
  listeners.forEach((listener) => listener())
}

/** Tests: forget the choices kept in memory (clear sessionStorage separately). */
export function resetTopicMenuState() {
  state = null
}
