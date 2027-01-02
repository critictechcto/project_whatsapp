import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RoleEnum } from '../../../api/types'
import { helpUrl } from '../../../config/site'
import { db } from '../../../mocks/db'
import { ids } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { visibleNavTree } from '../registry'
import { NAV_SECTIONS_STORAGE_KEY, resetNavSections } from './navSections'

const home = `/app/w/${ids.sharmaSweets}`

/** Gives the demo user this role in Sharma Sweets (the mock db is reset before each test). */
function setRole(role: RoleEnum) {
  const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)
  if (!membership) throw new Error('membership missing from seed')
  membership.role = role
}

async function findNav() {
  return screen.findByRole('navigation', { name: 'Workspace' })
}

function sectionButton(nav: HTMLElement, name: string) {
  return within(nav).getByRole('button', { name })
}

function topLevelLabels(nav: HTMLElement) {
  const list = nav.querySelector('ul')
  if (!list) throw new Error('no nav list')
  return Array.from(list.children).map((li) => {
    const control = li.querySelector('a, button')
    return control?.textContent?.trim()
  })
}

afterEach(() => {
  vi.restoreAllMocks()
  // Without storage the open sections live in memory for the page load; don't carry them over.
  resetNavSections()
})

describe('sidebar navigation', () => {
  it('groups pages into E-commerce, Marketing and Workspace sections in order', async () => {
    signIn()
    renderDashboard(home)
    const nav = await findNav()

    expect(topLevelLabels(nav)).toEqual(['Home', 'Inbox', 'Contacts', 'E-commerce', 'Marketing', 'Analytics', 'Workspace'])

    for (const name of ['E-commerce', 'Marketing', 'Workspace']) {
      const button = sectionButton(nav, name)
      expect(button).toHaveAttribute('aria-expanded', 'false')
      const list = document.getElementById(button.getAttribute('aria-controls') ?? '')
      expect(list).not.toBeNull()
      expect(list).not.toBeVisible()
    }
    expect(within(nav).queryByRole('link', { name: 'Orders' })).not.toBeInTheDocument()
  })

  it('opens the section holding the current page and keeps the others closed', async () => {
    signIn()
    renderDashboard(`${home}/orders`)
    const nav = await findNav()

    expect(sectionButton(nav, 'E-commerce')).toHaveAttribute('aria-expanded', 'true')
    const commerce = document.getElementById(sectionButton(nav, 'E-commerce').getAttribute('aria-controls') ?? '')!
    expect(within(commerce).getAllByRole('link').map((link) => link.textContent)).toEqual(['Catalog', 'Orders', 'Offers', 'Store'])
    expect(within(commerce).getByRole('link', { name: 'Orders' })).toHaveAttribute('aria-current', 'page')
    expect(sectionButton(nav, 'Marketing')).toHaveAttribute('aria-expanded', 'false')
    expect(sectionButton(nav, 'Workspace')).toHaveAttribute('aria-expanded', 'false')
  })

  it('toggles a section and remembers it across visits', async () => {
    signIn()
    const first = renderDashboard(home)
    let nav = await findNav()

    await first.user.click(sectionButton(nav, 'Marketing'))
    expect(sectionButton(nav, 'Marketing')).toHaveAttribute('aria-expanded', 'true')
    expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual(
      expect.arrayContaining(['Campaigns', 'Automations', 'Templates']),
    )
    expect(JSON.parse(window.localStorage.getItem(NAV_SECTIONS_STORAGE_KEY) ?? '{}')).toEqual({ marketing: true })

    // A later visit (new mount) opens it again from storage.
    first.unmount()
    const second = renderDashboard(home)
    nav = await findNav()
    expect(sectionButton(nav, 'Marketing')).toHaveAttribute('aria-expanded', 'true')

    await second.user.click(sectionButton(nav, 'Marketing'))
    expect(sectionButton(nav, 'Marketing')).toHaveAttribute('aria-expanded', 'false')
    expect(within(nav).queryByRole('link', { name: 'Campaigns' })).not.toBeInTheDocument()
    expect(JSON.parse(window.localStorage.getItem(NAV_SECTIONS_STORAGE_KEY) ?? '{}')).toEqual({ marketing: false })
  })

  it('opens a section when navigating into it from elsewhere', async () => {
    signIn()
    const { router } = renderDashboard(home)
    const nav = await findNav()
    expect(sectionButton(nav, 'Workspace')).toHaveAttribute('aria-expanded', 'false')

    await router.navigate(`${home}/team`)
    await waitFor(() => expect(sectionButton(nav, 'Workspace')).toHaveAttribute('aria-expanded', 'true'))
    expect(within(nav).getByRole('link', { name: 'Team' })).toHaveAttribute('aria-current', 'page')
  })

  it('works when localStorage is unavailable', async () => {
    // Only the nav key fails, so the (mock) session keeps working.
    const { getItem, setItem } = Storage.prototype
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (this: Storage, key: string) {
      if (key === NAV_SECTIONS_STORAGE_KEY) throw new Error('blocked')
      return getItem.call(this, key)
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key: string, value: string) {
      if (key === NAV_SECTIONS_STORAGE_KEY) throw new Error('blocked')
      setItem.call(this, key, value)
    })
    signIn()
    const { user } = renderDashboard(home)
    const nav = await findNav()

    await user.click(sectionButton(nav, 'E-commerce'))
    expect(sectionButton(nav, 'E-commerce')).toHaveAttribute('aria-expanded', 'true')
    expect(within(nav).getByRole('link', { name: 'Catalog' })).toBeInTheDocument()
  })

  it('hides pages below the member’s role but keeps plan-gated pages', async () => {
    signIn(ids.arjun) // agent
    const { user } = renderDashboard(home)
    const nav = await findNav()

    await user.click(sectionButton(nav, 'E-commerce'))
    await user.click(sectionButton(nav, 'Workspace'))
    const labels = within(nav)
      .getAllByRole('link')
      .map((link) => link.textContent)
    expect(labels).toEqual(expect.arrayContaining(['Catalog', 'Orders', 'Offers', 'WhatsApp', 'Team', 'Settings']))
    expect(labels).not.toContain('Store')
    expect(labels).not.toContain('Billing')
  })

  it.each(['owner', 'admin', 'agent', 'viewer'] as const)('shows Help to a %s, opening the help centre in a new tab', async (role) => {
    setRole(role)
    signIn()
    renderDashboard(home)
    const nav = await findNav()

    const help = within(nav).getByRole('link', { name: 'Help (opens in a new tab)' })
    expect(help).toHaveAttribute('href', helpUrl())
    expect(help).toHaveAttribute('href', 'https://upchatz.com/help/')
    expect(help).toHaveAttribute('target', '_blank')
    expect(help).toHaveAttribute('rel', 'noopener noreferrer')
    expect(within(help).getByText('(opens in a new tab)')).toHaveClass('sr-only')
    // The last row of the menu, below the sections, and not an area: no tour anchor, no alert mark.
    expect(nav.lastElementChild).toContainElement(help)
    expect(help).not.toHaveAttribute('data-tour')
    expect(help).not.toHaveAttribute('aria-describedby')
  })

  it('keeps the tour anchors to the nav items only', async () => {
    signIn()
    renderDashboard(home)
    const nav = await findNav()

    const anchors = Array.from(nav.querySelectorAll('[data-tour]')).map((element) => element.getAttribute('data-tour'))
    const itemIds = visibleNavTree('owner').flatMap((entry) => (entry.kind === 'item' ? [entry.item] : entry.items)).map((item) => item.id)
    expect(anchors).toEqual(itemIds)
  })

  it('shows Help in the phone menu too', async () => {
    signIn()
    const { user } = renderDashboard(home)
    await findNav()

    await user.click(screen.getByRole('button', { name: 'Open navigation' }))
    const drawer = await screen.findByRole('dialog')
    const help = within(drawer).getByRole('link', { name: 'Help (opens in a new tab)' })
    expect(help).toHaveAttribute('href', 'https://upchatz.com/help/')
    expect(help).toHaveAttribute('target', '_blank')
    expect(help).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('keeps the account menu in the sidebar', async () => {
    signIn()
    renderDashboard(home)
    expect(await screen.findByRole('button', { name: /Account menu for/ })).toBeInTheDocument()
  })
})

describe('visibleNavTree', () => {
  it('drops a section when the role can see none of its pages', () => {
    expect(visibleNavTree(undefined)).toEqual([])
    const viewer = visibleNavTree('viewer')
    const commerce = viewer.find((entry) => entry.kind === 'section' && entry.section.id === 'commerce')
    expect(commerce?.kind === 'section' && commerce.items.map((item) => item.id)).toEqual(['catalog', 'orders', 'offers'])
  })
})
