import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { type UserEvent } from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { helpHref } from '../../config/site'
import { HELP_MENU_STORAGE_KEY, resetTopicMenuState } from './components/topicMenuState'
import HelpApp from './HelpApp'
import { childGuides, guideBySlug, helpGuides, helpTopics } from './registry'

afterEach(() => {
  window.history.replaceState(null, '', '/')
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
  window.sessionStorage.clear()
  resetTopicMenuState()
  vi.restoreAllMocks()
})

/** Renders a guide and waits for its lazily loaded text. */
async function renderGuide(slug: string) {
  const guide = guideBySlug(slug)!
  window.history.replaceState(null, '', helpHref(slug))
  const view = render(<HelpApp pathname={helpHref(slug)} />)
  await screen.findByRole('heading', { level: 2, name: guide.headings[0].title })
  return view
}

/** A full page load: the menu state kept in memory goes, sessionStorage stays. */
async function loadPage(slug: string, previous: { unmount(): void }) {
  previous.unmount()
  resetTopicMenuState()
  return renderGuide(slug)
}

/**
 * The wide screen's menu beside the guide. The phone menu panel sits earlier in the page (in the
 * header), so while it is open it would be the first "Help topics" nav: skip it.
 */
function sidebar() {
  const menu = screen.getAllByRole('navigation', { name: 'Help topics' }).find((nav) => !nav.closest('#help-menu-panel'))
  if (!menu) throw new Error('help menu: no sidebar')
  return menu
}

function section(menu: HTMLElement, title: string) {
  const summary = [...menu.querySelectorAll('summary')].find((item) => item.textContent === title)
  if (!summary) throw new Error(`help menu: no section ${title}`)
  return { details: summary.closest('details')!, summary }
}

function openSections(menu: HTMLElement) {
  return [...menu.querySelectorAll('details')].filter((details) => details.open).map((details) => details.querySelector('summary')!.textContent)
}

function saved(): Record<string, boolean> {
  return JSON.parse(window.sessionStorage.getItem(HELP_MENU_STORAGE_KEY) ?? '{}')
}

/**
 * Browsers turn Enter and Space on a focused summary into a click on it (the native disclosure
 * button); jsdom doesn't. The test presses the key, checks nothing on the page cancels it, then
 * activates the summary as the browser would. The toggle event fires in a task after that.
 */
async function pressOnSummary(user: UserEvent, summary: HTMLElement, key: 'Enter' | ' ') {
  summary.focus()
  expect(summary).toHaveFocus()
  expect(fireEvent.keyDown(summary, { key }), key).toBe(true)
  expect(fireEvent.keyUp(summary, { key }), key).toBe(true)
  await user.click(summary)
}

describe('help menu sections', () => {
  it('opens only the section of the current page, with a split guide’s pages nested in it', async () => {
    await renderGuide('api-error-codes')
    const menu = sidebar()
    expect(menu.querySelectorAll('details')).toHaveLength(helpTopics.length)
    expect(openSections(menu)).toEqual(['Developer API'])

    const api = section(menu, 'Developer API').details
    const pages = within(api).getByRole('list', { name: 'API overview: pages' })
    expect(within(pages).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(
      childGuides('developer-api').map((page) => helpHref(page.slug)),
    )
    expect(within(pages).getByRole('link', { name: 'Error codes' })).toHaveAttribute('aria-current', 'page')
    // Folded sections keep their links in the page.
    expect(within(section(menu, 'Get started').details).getByRole('link', { name: 'Create your account' })).toHaveAttribute(
      'href',
      helpHref('create-upchatz-account'),
    )
    expect(within(section(menu, 'Grow and fix').details).getByRole('list', { name: 'Why a message failed: pages' })).toBeInTheDocument()
  })

  it('lets Enter and Space through on a topic, toggles it on activation, and marks a closed section holding the current page', async () => {
    const user = userEvent.setup()
    await renderGuide('api-send-message')
    const menu = sidebar()
    const payments = section(menu, 'Payments')

    await pressOnSummary(user, payments.summary, 'Enter')
    expect(payments.details.open).toBe(true)
    expect(saved()).toEqual({ payments: true })
    await pressOnSummary(user, payments.summary, ' ')
    expect(payments.details.open).toBe(false)
    expect(saved()).toEqual({ payments: false })

    const api = section(menu, 'Developer API')
    expect(api.summary).not.toHaveClass('bg-ink/[0.06]')
    await pressOnSummary(user, api.summary, 'Enter')
    expect(api.details.open).toBe(false)
    expect(api.summary).toHaveClass('bg-ink/[0.06]')
    expect(openSections(menu)).toEqual([])
  })

  it('keeps other sections open when the reader opens one', async () => {
    const user = userEvent.setup()
    await renderGuide('api-send-message')
    const menu = sidebar()
    await user.click(section(menu, 'Payments').summary)
    await user.click(section(menu, 'Get started').summary)
    expect(openSections(menu)).toEqual(['Get started', 'Payments', 'Developer API'])
    await user.click(section(menu, 'Grow and fix').summary)
    expect(openSections(menu)).toEqual(['Get started', 'Payments', 'Developer API', 'Grow and fix'])
  })

  it('opens the section of each page the reader moves to and keeps their choices for the visit', async () => {
    const user = userEvent.setup()
    let view = await renderGuide('api-send-message')
    await user.click(section(sidebar(), 'Payments').summary)
    // The reader closes the current page's section.
    await user.click(section(sidebar(), 'Developer API').summary)
    expect(openSections(sidebar())).toEqual(['Payments'])

    // Another page of the same section opens it again.
    view = await loadPage('api-error-codes', view)
    expect(openSections(sidebar())).toEqual(['Payments', 'Developer API'])

    // A page in another section opens that one; Developer API stays as the reader left it (closed),
    // Payments stays open.
    view = await loadPage('connect-whatsapp-number', view)
    expect(openSections(sidebar())).toEqual(['Connect your number', 'Payments'])

    // A section that was only open for its page folds again once the reader moves on.
    view = await loadPage('first-message', view)
    expect(openSections(sidebar())).toEqual(['Payments', 'Start messaging'])
    view.unmount()
  })

  it('still folds and unfolds when sessionStorage is blocked, keeping the choices in memory', async () => {
    const blocked = () => {
      throw new DOMException('The operation is insecure.', 'SecurityError')
    }
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(blocked)
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(blocked)
    const user = userEvent.setup()
    let view = await renderGuide('api-send-message')
    expect(openSections(sidebar())).toEqual(['Developer API'])
    await user.click(section(sidebar(), 'Payments').summary)
    expect(openSections(sidebar())).toEqual(['Payments', 'Developer API'])

    // Moving to another page in this session keeps the choice in memory.
    view.unmount()
    view = await renderGuide('connect-whatsapp-number')
    expect(openSections(sidebar())).toEqual(['Connect your number', 'Payments'])
    view.unmount()
  })

  it('shows the same sections in the phone menu, with the current page marked, scrolled into view and 44 px rows', async () => {
    const scrolled: Element[] = []
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      scrolled.push(this)
    })
    const user = userEvent.setup()
    await renderGuide('api-activity-and-limits')
    await user.click(section(sidebar(), 'Payments').summary)

    await user.click(screen.getByRole('button', { name: 'Menu' }))
    const panel = document.getElementById('help-menu-panel')!
    const menu = within(panel).getByRole('navigation', { name: 'Help topics' })
    expect(openSections(menu)).toEqual(['Payments', 'Developer API'])
    const current = within(menu).getByRole('link', { name: 'Activity and limits' })
    expect(current).toHaveAttribute('aria-current', 'page')
    expect(scrolled).toEqual([current])

    for (const link of within(menu).getAllByRole('link')) expect(link, link.textContent ?? '').toHaveClass('min-h-11')
    for (const summary of menu.querySelectorAll('summary')) expect(summary).toHaveClass('min-h-11')
    // The wide sidebar's rows grow to 44 px on touch screens only.
    expect(section(sidebar(), 'Payments').summary).toHaveClass('min-h-9', 'touch:min-h-11')

    // Both menus share the reader's choices.
    await user.click(section(menu, 'Get started').summary)
    // The sidebar follows once the toggle event (a task after the click) has run.
    await waitFor(() => expect(openSections(sidebar())).toEqual(['Get started', 'Payments', 'Developer API']))

    // With the current page's section closed, the menu opens scrolled to that section's heading.
    await user.click(section(menu, 'Developer API').summary)
    await user.click(screen.getByRole('button', { name: 'Menu' }))
    scrolled.length = 0
    await user.click(screen.getByRole('button', { name: 'Menu' }))
    const reopened = within(document.getElementById('help-menu-panel')!).getByRole('navigation', { name: 'Help topics' })
    expect(section(reopened, 'Developer API').details.open).toBe(false)
    expect(scrolled).toEqual([section(reopened, 'Developer API').summary])
  })

  it('moves the chevron only when the reader allows motion', async () => {
    await renderGuide('api-send-message')
    const chevron = section(sidebar(), 'Payments').summary.querySelector('svg')!
    expect(chevron).toHaveClass('group-open/topic:rotate-90', 'motion-safe:transition-transform')
    // Every transition class is behind motion-safe:, so reduced motion gets none; there's no height animation.
    const motion = chevron.getAttribute('class')!.split(/\s+/).filter((name) => /transition|duration|ease/.test(name))
    expect(motion.length).toBeGreaterThan(0)
    for (const name of motion) expect(name).toMatch(/^motion-safe:/)
  })

  it('leaves the help home unfolded: the page and its menu list every topic', async () => {
    const user = userEvent.setup()
    render(<HelpApp pathname={helpHref()} />)
    await screen.findByRole('heading', { level: 1, name: 'UpChatz Help Centre' })
    const main = screen.getByRole('main')
    for (const topic of helpTopics) expect(within(main).getByRole('heading', { level: 2, name: topic.title })).toBeInTheDocument()
    expect(document.querySelector('details')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Menu' }))
    const menu = within(document.getElementById('help-menu-panel')!).getByRole('navigation', { name: 'Help topics' })
    expect(menu.querySelector('details')).toBeNull()
    for (const topic of helpTopics) expect(within(menu).getByText(topic.title)).toBeInTheDocument()
    // Main guides only: the pages of a split guide are listed on its main page (and on this page's body).
    const hrefs = [...menu.querySelectorAll('a[href]')].map((link) => link.getAttribute('href'))
    for (const guide of helpGuides) expect(hrefs.includes(helpHref(guide.slug)), guide.slug).toBe(!guide.parent)
    expect(within(menu).getByRole('link', { name: 'Help Centre home' })).toHaveAttribute('aria-current', 'page')
  })
})
