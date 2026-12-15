import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { hydrateRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { isSetupChecklistPath, site } from '../../config/site'
import { extraPages, render as prerender } from '../../entry-server'
import { checklistItemCount, checklistSections, setupChecklistFaq, setupChecklistJsonLd, setupChecklistMeta } from './content'
import { SetupChecklistPage } from './SetupChecklistPage'

const pathname = `${import.meta.env.BASE_URL}whatsapp-api-setup-checklist/`
const STORAGE_KEY = 'upchatz.setupChecklist'

beforeEach(() => window.localStorage.removeItem(STORAGE_KEY))

afterEach(() => {
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
})

describe('WhatsApp Business API setup checklist page', () => {
  it('lives at a stable URL that the site links to and the prerender writes', () => {
    expect(site.links.setupChecklist).toBe(pathname)
    expect(isSetupChecklistPath(pathname)).toBe(true)
    expect(isSetupChecklistPath(pathname.replace(/\/$/, ''))).toBe(true)
    expect(isSetupChecklistPath(`${import.meta.env.BASE_URL}`)).toBe(false)
    expect(extraPages.map((page) => page.pathname)).toContain(pathname)
  })

  it('lists every section and item with a checkbox, and the FAQ', () => {
    render(<SetupChecklistPage />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('WhatsApp Business API setup checklist')
    for (const section of checklistSections) {
      expect(screen.getByRole('heading', { name: new RegExp(section.title) })).toBeInTheDocument()
    }
    expect(screen.getAllByRole('checkbox')).toHaveLength(checklistItemCount)
    expect(screen.getByRole('checkbox', { name: /A payment method in WhatsApp Manager/ })).not.toBeChecked()
    for (const item of setupChecklistFaq) expect(screen.getByText(item.question)).toBeInTheDocument()
    expect(screen.getByText(`0 of ${checklistItemCount} done`)).toBeInTheDocument()
  })

  it('saves ticks in this browser and restores them on the next visit', async () => {
    const user = userEvent.setup()
    const { unmount } = render(<SetupChecklistPage />)

    await user.click(screen.getByRole('checkbox', { name: /A Facebook account/ }))
    await user.click(screen.getByRole('checkbox', { name: /A display name/ }))
    expect(screen.getByText(`2 of ${checklistItemCount} done`)).toBeInTheDocument()
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY)!)).toEqual(['facebook-account', 'display-name'])
    unmount()

    render(<SetupChecklistPage />)
    expect(await screen.findByRole('checkbox', { name: /A Facebook account/ })).toBeChecked()
    await vi.waitFor(() => expect(screen.getByRole('checkbox', { name: /A Facebook account/ })).toBeChecked())

    await user.click(screen.getByRole('button', { name: 'Clear ticks' }))
    expect(screen.getByRole('checkbox', { name: /A Facebook account/ })).not.toBeChecked()
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY)!)).toEqual([])
  })

  it('ignores a damaged saved value', () => {
    window.localStorage.setItem(STORAGE_KEY, '{not json')
    render(<SetupChecklistPage />)
    expect(screen.getByText(`0 of ${checklistItemCount} done`)).toBeInTheDocument()
  })

  it('has a title and description that fit in search results', () => {
    render(<SetupChecklistPage />)
    expect(document.title).toBe(setupChecklistMeta.title)
    expect(setupChecklistMeta.title.length).toBeLessThanOrEqual(60)
    expect(setupChecklistMeta.description.length).toBeLessThanOrEqual(155)
  })

  it('gives search engines structured data that matches the visible FAQ, with hedged Meta copy', () => {
    const [page, faq] = setupChecklistJsonLd('https://upchatz.com/')
    expect(page).toMatchObject({ '@type': 'WebPage', url: 'https://upchatz.com/whatsapp-api-setup-checklist/' })
    expect(faq.mainEntity).toHaveLength(setupChecklistFaq.length)
    const text = JSON.stringify([checklistSections, setupChecklistFaq])
    expect(text).not.toMatch(/Meta[- ]approved|partner|certified/i)
  })
})

// hydrateRoot is called directly (not through Testing Library), so opt in to act() here.
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

describe('setup checklist prerender', () => {
  let container: HTMLDivElement | null = null
  let root: Root | null = null

  afterEach(() => {
    act(() => root?.unmount())
    root = null
    container?.remove()
    container = null
  })

  it('renders the page at build time and hydrates it without mismatches, even with saved ticks', async () => {
    const markup = await prerender(pathname)
    expect(markup).toContain('id="main"')
    expect(markup).toContain('WhatsApp Business API setup checklist')
    expect(markup).toContain(setupChecklistFaq[0].answer.slice(0, 40))
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(['facebook-account']))

    container = document.createElement('div')
    container.innerHTML = markup
    document.body.append(container)
    const heading = container.querySelector('h1')

    const errors: unknown[] = []
    const consoleError = vi.spyOn(console, 'error').mockImplementation((...args) => errors.push(args))
    await act(async () => {
      root = hydrateRoot(
        container!,
        <StrictMode>
          <App path={pathname} />
        </StrictMode>,
        { onRecoverableError: (error) => errors.push(error) },
      )
    })
    // The page is a lazy chunk: wait until it has hydrated and loaded the saved ticks.
    await vi.waitFor(() => expect(container!.querySelector<HTMLInputElement>('#check-facebook-account')!.checked).toBe(true))
    consoleError.mockRestore()

    expect(errors).toEqual([])
    expect(container.querySelector('h1')).toBe(heading)
  })
})
