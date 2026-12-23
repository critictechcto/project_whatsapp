import { act, render, screen, within } from '@testing-library/react'
import { StrictMode } from 'react'
import { hydrateRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { isPricingCalculatorPath, site } from '../../config/site'
import { extraPages, render as prerender } from '../../entry-server'
import { server } from '../../mocks/node'
import { publicPlansHandler } from '../landing/lib/publicPlansFixture'
import { pricingCalculatorFaq, pricingCalculatorJsonLd, pricingCalculatorMeta } from './content'
import { PricingCalculatorPage } from './PricingCalculatorPage'

const pathname = `${import.meta.env.BASE_URL}whatsapp-api-pricing-calculator/`

afterEach(() => {
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
})

describe('WhatsApp API pricing calculator page', () => {
  it('lives at a stable, searchable URL that the site links to', () => {
    expect(site.links.pricingCalculator).toBe(pathname)
    expect(isPricingCalculatorPath(pathname)).toBe(true)
    expect(isPricingCalculatorPath(pathname.replace(/\/$/, ''))).toBe(true)
    expect(isPricingCalculatorPath(`${import.meta.env.BASE_URL}`)).toBe(false)
  })

  it('explains Meta’s pricing, then shows the calculator and Meta’s rates once loaded', async () => {
    server.use(publicPlansHandler())
    render(<PricingCalculatorPage />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('WhatsApp Business API pricing calculator')
    expect(screen.getByRole('heading', { name: 'How WhatsApp Business API pricing works in India' })).toBeInTheDocument()
    for (const item of pricingCalculatorFaq) expect(screen.getByText(item.question)).toBeInTheDocument()
    expect(screen.getByTestId('cost-estimate-placeholder')).toBeInTheDocument()

    await screen.findByTestId('cost-total')
    const rates = screen.getByRole('table', { name: /message categories and Meta’s rates/ })
    expect(within(rates).getByRole('row', { name: /Marketing/ })).toHaveTextContent('₹0.8631 per message')
    expect(within(rates).getByRole('row', { name: /Service/ })).toHaveTextContent('First 1,000 free per number each month, then ₹0.115')
    expect(screen.getAllByText(/as of 1 October 2026/).length).toBeGreaterThan(0)
  })

  it('pitches the paid trial without numbers first, then with the trial terms from the same request', async () => {
    const requests = vi.fn()
    server.use(publicPlansHandler({}, { onRequest: requests }))
    render(<PricingCalculatorPage />)

    const pitch = screen.getByTestId('calculator-trial')
    expect(pitch).toHaveTextContent('start with a paid trial of the Complete plan, with no automatic charge after it.')
    for (const link of screen.getAllByRole('link', { name: 'Start your trial' })) expect(link).toHaveAttribute('href', site.links.signup)

    await vi.waitFor(() =>
      expect(pitch).toHaveTextContent('start with a 14-day trial of the Complete plan for ₹99, with no automatic charge after it.'),
    )
    expect(document.body.textContent).not.toMatch(/free trial|no card/i)
    expect(requests).toHaveBeenCalledTimes(1)
  })

  it('sets its title and canonical link, updating prerendered tags instead of adding more', () => {
    const canonical = document.createElement('link')
    canonical.rel = 'canonical'
    canonical.href = `https://${site.domain}/whatsapp-api-pricing-calculator/`
    document.head.append(canonical)

    render(<PricingCalculatorPage />)

    expect(document.title).toBe(pricingCalculatorMeta.title)
    expect(document.querySelectorAll('link[rel="canonical"]')).toHaveLength(1)
    expect(document.querySelector('link[rel="canonical"]')).toBe(canonical)
    expect(document.querySelector('meta[property="og:url"]')).toHaveAttribute(
      'content',
      `https://${site.domain}/whatsapp-api-pricing-calculator/`,
    )
  })

  it('has a title and description that fit in search results', () => {
    expect(pricingCalculatorMeta.title.length).toBeLessThanOrEqual(60)
    expect(pricingCalculatorMeta.description.length).toBeLessThanOrEqual(155)
  })

  it('gives search engines structured data that matches the visible FAQ', () => {
    const [app, faq] = pricingCalculatorJsonLd('https://upchatz.com/')
    expect(app).toMatchObject({
      '@type': 'WebApplication',
      url: 'https://upchatz.com/whatsapp-api-pricing-calculator/',
      offers: { price: '0', priceCurrency: 'INR' },
    })
    expect(faq.mainEntity).toHaveLength(pricingCalculatorFaq.length)
    expect(extraPages.map((page) => page.pathname)).toContain(pathname)
    // Meta copy stays hedged and makes no endorsement claim.
    const text = JSON.stringify([app, faq])
    expect(text).toContain('Meta’s current')
    expect(text).not.toMatch(/Meta[- ]approved|partner|certified/i)
  })
})

// hydrateRoot is called directly (not through Testing Library), so opt in to act() here.
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

describe('pricing calculator prerender', () => {
  let container: HTMLDivElement | null = null
  let root: Root | null = null

  afterEach(() => {
    act(() => root?.unmount())
    root = null
    container?.remove()
    container = null
  })

  it('renders the page at build time and hydrates it without mismatches', async () => {
    const markup = await prerender(pathname)
    expect(markup).toContain('id="main"')
    expect(markup).toContain('WhatsApp Business API pricing calculator')
    expect(markup).toContain(pricingCalculatorFaq[0].answer.slice(0, 40))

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
    // The page is a lazy chunk: wait until it has hydrated.
    await vi.waitFor(() => expect(container!.querySelector('h1')).toBe(heading))
    await act(async () => {})
    consoleError.mockRestore()

    expect(errors).toEqual([])
    expect(container.querySelector('h1')).toBe(heading)
  })
})
