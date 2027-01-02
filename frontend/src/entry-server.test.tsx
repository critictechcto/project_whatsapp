import { act, StrictMode } from 'react'
import { hydrateRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { helpHref } from './config/site'
import { extraPages, render } from './entry-server'
import { HELP_MENU_STORAGE_KEY, resetTopicMenuState } from './features/help/components/topicMenuState'
import { helpGuides, helpTopics } from './features/help/registry'

function mockReducedMotion(reduce: boolean) {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: reduce && query.includes('prefers-reduced-motion: reduce'),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as MediaQueryList,
  )
}

// hydrateRoot is called directly (not through Testing Library), so opt in to act() here.
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

describe('landing page prerender', () => {
  let container: HTMLDivElement | null = null
  let root: Root | null = null

  afterEach(() => {
    // Unmount so the page's timers stop before the worker tears down.
    act(() => root?.unmount())
    root = null
    container?.remove()
    container = null
  })

  it.each([false, true])('hydrates without mismatches (reduced motion: %s)', async (reduce) => {
    // The real prerender runs in Node, where no media query matches; the visitor's browser may differ.
    mockReducedMotion(false)
    const markup = await render()
    expect(markup).toContain('id="main"')
    mockReducedMotion(reduce)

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
          <App />
        </StrictMode>,
        { onRecoverableError: (error) => errors.push(error) },
      )
    })
    consoleError.mockRestore()

    expect(errors).toEqual([])
    // Hydration kept the prerendered nodes instead of rendering the page again.
    expect(container.querySelector('h1')).toBe(heading)
  })
})

describe('prerendered pages and their head tags', () => {
  // The trial is paid (docs/contracts/billing-paid-trial.md): never "free trial", "no card" and the like.
  // "Free" about Meta's free service replies or the free calculator tool is factual and allowed.
  const FREE_TRIAL = /free trial|free for \d+|\d+[- ]day free|trial (is )?free|no card|card (is )?(not )?required|without a card/i
  const base = import.meta.env.BASE_URL

  it.each([base, ...extraPages.map((page) => page.pathname), `${base}terms/`, `${base}privacy/`, `${base}contact/`, `${base}missing-page/`])(
    '%s never calls the trial free and shows no trial price before the API answers',
    async (path) => {
      mockReducedMotion(false)
      const markup = await render(path)
      expect(markup.length).toBeGreaterThan(1000)
      const text = markup.replace(/<[^>]+>/g, ' ')
      expect(text).not.toMatch(FREE_TRIAL)
      // Trial numbers arrive only after hydration.
      expect(text).not.toMatch(/\d+-day trial|₹\s?99\b/)
    },
  )

  it('prerenders the landing page’s trial line under the hero button without numbers', async () => {
    mockReducedMotion(false)
    const text = (await render(base)).replace(/<[^>]+>/g, ' ')
    expect(text).toContain('A paid trial of Complete, then a lower first month')
    // The first-month offer's amounts arrive only after hydration, too.
    expect(text).not.toMatch(/\d+% off your first month|First month ₹/)
  })

  it('prerenders the landing page’s links to the help centre: the navbar item and the guides line', async () => {
    mockReducedMotion(false)
    const markup = await render(base)
    expect(markup).toMatch(new RegExp(`<a[^>]*href="${base}help/"[^>]*>Help</a>`))
    expect(markup).toContain('Step-by-step guides')
    for (const slug of ['how-setup-works', 'connect-whatsapp-number', 'meta-payment-method', 'setup-problems']) {
      expect(markup).toContain(`href="${base}help/${slug}/"`)
    }
    expect(markup).toContain('See all guides')
  })

  it('keeps "free trial" out of the extra pages’ titles, descriptions and structured data', () => {
    for (const page of extraPages) {
      const head = JSON.stringify([page.title, page.description, page.jsonLd('https://upchatz.com/')])
      expect(head).not.toMatch(FREE_TRIAL)
    }
  })
})

describe('help centre prerender', () => {
  let container: HTMLDivElement | null = null
  let root: Root | null = null

  afterEach(() => {
    act(() => root?.unmount())
    root = null
    container?.remove()
    container = null
  })

  const base = import.meta.env.BASE_URL

  it.each([
    [`${base}help/`, 'UpChatz Help Centre', 'New here? Start with step 1'],
    [`${base}help/create-upchatz-account/`, 'Create your UpChatz account and confirm your email', 'What you can do before the trial'],
    [`${base}help/message-not-delivered/`, 'Why a WhatsApp message failed', 'Find your code'],
    // Pages of the split guides: a nested menu, a longer breadcrumb and shared components, prerendered the same way.
    [`${base}help/failed-customer-number/`, 'Message failed: the customer’s number or phone', 'What it means'],
    [`${base}help/api-send-message/`, 'Send a message with the API', 'Retry safely with the same reference'],
  ])('renders %s at build time and hydrates it without mismatches', async (path, title, text) => {
    mockReducedMotion(false)
    const markup = await render(path)
    expect(markup).toContain('id="main"')
    expect(markup).toContain(title)
    // The guide's text is a lazy chunk: the prerender waits for it.
    expect(markup).toContain(text)

    container = document.createElement('div')
    container.innerHTML = markup
    document.body.append(container)
    const heading = container.querySelector('h1')

    const errors: unknown[] = []
    // In development builds React warns when the server and the browser renderer have rendered the same
    // context: here both run in one process, and the server marks contexts it rendered after a lazy chunk
    // resumed. A browser never runs the server renderer, so that one warning is not a hydration problem.
    const consoleError = vi.spyOn(console, 'error').mockImplementation((...args) => {
      if (!String(args[0]).startsWith('Detected multiple renderers concurrently rendering the same context provider')) errors.push(args)
    })
    await act(async () => {
      root = hydrateRoot(
        container!,
        <StrictMode>
          <App path={path} />
        </StrictMode>,
        { onRecoverableError: (error) => errors.push(error) },
      )
    })
    // Wait until the lazy chunks have hydrated: the search box is interactive then.
    await vi.waitFor(() => {
      const box = container!.querySelector<HTMLInputElement>('input[role="combobox"]')
      expect(box && Object.keys(box).some((key) => key.startsWith('__reactProps'))).toBe(true)
    })
    await act(async () => {})
    consoleError.mockRestore()

    expect(errors).toEqual([])
    expect(container.querySelector('h1')).toBe(heading)
    expect(container.textContent).toContain(text)
  })

  /** The titles of the open sections of a page's first topic menu (the wide sidebar). */
  function openSections(root: ParentNode) {
    const menu = root.querySelector('nav[aria-label="Help topics"]')!
    return [...menu.querySelectorAll('details')].filter((details) => details.open).map((details) => details.querySelector('summary')!.textContent)
  }

  it('prerenders every guide link in the folded menu, with only the current page’s section open', async () => {
    mockReducedMotion(false)
    const markup = await render(`${base}help/api-error-codes/`)
    const page = new DOMParser().parseFromString(markup, 'text/html')
    const menu = page.querySelector('nav[aria-label="Help topics"]')!
    // Folded sections keep their links in the markup, for search engines and readers without JavaScript.
    const hrefs = [...menu.querySelectorAll('a[href]')].map((link) => link.getAttribute('href'))
    for (const guide of helpGuides) expect(hrefs, guide.slug).toContain(helpHref(guide.slug))
    expect(menu.querySelectorAll('details')).toHaveLength(helpTopics.length)
    expect(openSections(page)).toEqual(['Developer API'])
    // Parsed in its own document: read the attribute directly rather than through jest-dom.
    expect(menu.querySelector('[aria-current="page"]')?.getAttribute('href')).toBe(helpHref('api-error-codes'))
  })

  /**
   * Prerenders a help page, lets `before` change the markup as the reader might before the scripts
   * run, then hydrates it. Returns console errors (hydration warnings) and recoverable errors apart.
   */
  async function hydrateHelpPage(path: string, before: (page: HTMLElement) => void = () => {}) {
    mockReducedMotion(false)
    const markup = await render(path)
    container = document.createElement('div')
    container.innerHTML = markup
    document.body.append(container)
    const heading = container.querySelector('h1')
    before(container)

    const warnings: unknown[] = []
    const recoverable: unknown[] = []
    const consoleError = vi.spyOn(console, 'error').mockImplementation((...args) => {
      if (!String(args[0]).startsWith('Detected multiple renderers concurrently rendering the same context provider')) warnings.push(args)
    })
    try {
      await act(async () => {
        root = hydrateRoot(
          container!,
          <StrictMode>
            <App path={path} />
          </StrictMode>,
          { onRecoverableError: (error) => recoverable.push(error) },
        )
      })
      await vi.waitFor(() => {
        const box = container!.querySelector<HTMLInputElement>('input[role="combobox"]')
        expect(box && Object.keys(box).some((key) => key.startsWith('__reactProps'))).toBe(true)
      })
      // The toggle events of sections React opened fire in a task of their own.
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0))
      })
    } finally {
      consoleError.mockRestore()
    }
    expect(container.querySelector('h1')).toBe(heading)
    return { page: container, warnings, recoverable }
  }

  function sectionIn(page: ParentNode, title: string) {
    const menu = page.querySelector('nav[aria-label="Help topics"]')!
    return [...menu.querySelectorAll('details')].find((details) => details.querySelector('summary')!.textContent === title)!
  }

  it('hydrates a help page without mismatches when the reader opened sections earlier, then applies them', async () => {
    resetTopicMenuState()
    window.sessionStorage.setItem(HELP_MENU_STORAGE_KEY, JSON.stringify({ 'get-started': true, payments: true, 'developer-api': false }))
    try {
      const { page, warnings, recoverable } = await hydrateHelpPage(`${base}help/api-send-message/`, (markup) => {
        expect(openSections(markup)).toEqual(['Developer API'])
      })
      expect(warnings).toEqual([])
      expect(recoverable).toEqual([])
      // After hydration the saved choices apply; the current page's section opens on arrival, whatever was saved.
      expect(openSections(page)).toEqual(['Get started', 'Payments', 'Developer API'])
    } finally {
      window.sessionStorage.removeItem(HELP_MENU_STORAGE_KEY)
      resetTopicMenuState()
    }
  })

  it('keeps a section the reader opened before the page was interactive', async () => {
    resetTopicMenuState()
    try {
      // A tap on the summary while the scripts load: the browser opens it, with no React listener yet.
      const { page, recoverable } = await hydrateHelpPage(`${base}help/api-send-message/`, (markup) => {
        sectionIn(markup, 'Start messaging').open = true
      })
      // React may warn in development that `open` differs from the server markup; nothing breaks.
      expect(recoverable).toEqual([])
      expect(openSections(page)).toEqual(['Start messaging', 'Developer API'])
      expect(JSON.parse(window.sessionStorage.getItem(HELP_MENU_STORAGE_KEY) ?? '{}')).toEqual({ 'start-messaging': true })
    } finally {
      window.sessionStorage.removeItem(HELP_MENU_STORAGE_KEY)
      resetTopicMenuState()
    }
  })
})
