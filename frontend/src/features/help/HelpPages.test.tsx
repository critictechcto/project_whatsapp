import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { helpHref, site } from '../../config/site'
import { helpNavigation } from './components/context'
import HelpApp from './HelpApp'
import { guideBySlug, guideLabel, helpGuides, helpRouteFor, neighbours, type HelpGuide } from './registry'
import { guideMeta } from './seo'
import { setupProblems } from './setupProblems'
import { FAILURE_GUIDE_SLUG, failureCodes, failureHelpAnchor, OTHER_CODE_ANCHOR } from '../../components/app/whatsapp/failureCodes'

const base = import.meta.env.BASE_URL
const published = helpGuides.filter((guide) => guide.status === 'published')

afterEach(() => {
  window.history.replaceState(null, '', '/')
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
  vi.restoreAllMocks()
})

/** Renders a guide and waits for its lazily loaded text. */
async function renderGuide(guide: HelpGuide) {
  // Links to landing sections depend on the current address, as in the browser.
  window.history.replaceState(null, '', helpHref(guide.slug))
  const view = render(<HelpApp pathname={helpHref(guide.slug)} />)
  if (guide.status === 'published') {
    await screen.findByRole('heading', { level: 2, name: guide.headings[0].title })
  }
  return view
}

describe('help pages', () => {
  it('renders the help home with search, the first step and every topic with its guides', async () => {
    render(<App path={`${base}help/`} />)
    // The help centre is a lazy chunk.
    await screen.findByRole('heading', { level: 1, name: 'UpChatz Help Centre' })
    expect(screen.getByRole('combobox', { name: 'Search the help centre' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /New here\? Start with step 1/ })).toHaveAttribute('href', helpHref('how-setup-works'))
    const main = screen.getByRole('main')
    for (const guide of helpGuides) {
      expect(within(main).getByRole('link', { name: new RegExp(`^${escape(guideLabel(guide))}`) })).toHaveAttribute('href', helpHref(guide.slug))
    }
    expect(document.title).toBe('UpChatz Help Centre: WhatsApp Business API setup guides')
  })

  it.each(helpGuides.map((guide) => [guide.slug, guide] as const))('%s has a page, in the menu with the current page marked', async (_, guide) => {
    await renderGuide(guide)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(guide.title)
    expect(document.title).toBe(guideMeta(guide).title)
    const menu = screen.getAllByRole('navigation', { name: 'Help topics' })[0]
    for (const item of helpGuides) {
      const link = within(menu).getByRole('link', { name: guideLabel(item) })
      expect(link).toHaveAttribute('href', helpHref(item.slug))
      if (item === guide) expect(link).toHaveAttribute('aria-current', 'page')
      else expect(link).not.toHaveAttribute('aria-current')
    }
    // Previous and Next follow the registry.
    const { previous, next } = neighbours(guide.slug)
    const pager = screen.getByRole('navigation', { name: 'Previous and next guides' })
    if (previous) expect(within(pager).getByRole('link', { name: /Previous/ })).toHaveAttribute('href', helpHref(previous.slug))
    if (next) expect(within(pager).getByRole('link', { name: /Next/ })).toHaveAttribute('href', helpHref(next.slug))
    // Contact details come from config/site.ts.
    expect(screen.getByRole('link', { name: `Email ${site.email.support}` })).toHaveAttribute('href', `mailto:${site.email.support}`)
  })

  it('keeps published guides indexable, with a last-checked date', async () => {
    const guide = guideBySlug('create-upchatz-account')!
    await renderGuide(guide)
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull()
    expect(screen.getByRole('main')).toHaveTextContent('Last checked 25 December 2026')
    expect(document.querySelector('link[rel="canonical"]')).toHaveAttribute('href', 'https://upchatz.com/help/create-upchatz-account/')
  })

  it.each(published.map((guide) => [guide.slug, guide] as const))(
    '%s renders every registry heading, and "On this page" links to them',
    async (_, guide) => {
      await renderGuide(guide)
      for (const heading of guide.headings) {
        expect(document.getElementById(heading.id)).toHaveTextContent(heading.title)
      }
      for (const nav of screen.getAllByRole('navigation', { name: 'On this page' })) {
        expect(within(nav).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(
          guide.headings.map((heading) => `#${heading.id}`),
        )
      }
    },
  )

  it.each(published.map((guide) => [guide.slug, guide] as const))('%s has no broken help links', async (_, guide) => {
    await renderGuide(guide)
    // The guide and its menus; the site footer's links are tested with the footer.
    const links = [...document.body.querySelectorAll<HTMLAnchorElement>('a[href]')]
      .filter((link) => !link.closest('footer'))
      .map((link) => link.getAttribute('href')!)
    for (const href of links) {
      if (href.startsWith('#')) {
        expect(document.getElementById(href.slice(1)), href).not.toBeNull()
        continue
      }
      if (!href.startsWith(`${base}help`)) continue
      const [pathname, hash] = href.split('#')
      const route = helpRouteFor(pathname)
      expect(route.kind, href).not.toBe('not-found')
      if (hash) {
        if (route.kind === 'guide') {
          // The failure guide also has an anchor for every code (`#code-131048`).
          const codeAnchors =
            route.guide.slug === FAILURE_GUIDE_SLUG ? failureCodes.flatMap((entry) => [entry.anchor, ...entry.codes.map((code) => `code-${code}`)]) : []
          expect([...route.guide.headings.map((heading) => heading.id), ...codeAnchors], href).toContain(hash)
        }
        else expect(helpGuides.map((item) => item.topic), href).toContain(hash)
      }
    }
  })

  it('shows every setup problem with its answer, as in its FAQ data', async () => {
    await renderGuide(guideBySlug('setup-problems')!)
    const main = screen.getByRole('main')
    for (const item of setupProblems) {
      expect(within(main).getByRole('heading', { level: 3, name: item.question })).toBeInTheDocument()
      expect(main).toHaveTextContent(item.answer)
    }
  })

  it('gives every code the dashboard links to a section on the failed-message guide', async () => {
    await renderGuide(guideBySlug(FAILURE_GUIDE_SLUG)!)
    const main = screen.getByRole('main')
    for (const entry of failureCodes) {
      expect(document.getElementById(entry.anchor), entry.anchor).not.toBeNull()
      for (const code of entry.codes) {
        // The anchor the dashboard links to, and `#code-<code>` for each of Meta's numbered codes.
        expect(document.getElementById(failureHelpAnchor(code)), code).not.toBeNull()
        if (/^\d+$/.test(code)) expect(document.getElementById(`code-${code}`), code).not.toBeNull()
      }
    }
    expect(document.getElementById(OTHER_CODE_ANCHOR)?.closest('section')).toHaveTextContent(site.email.support)
    // The jump list works without JavaScript: plain links to the sections.
    const jump = within(main).getByRole('navigation', { name: 'Find your code' })
    expect(within(jump).getByRole('link', { name: '131049' })).toHaveAttribute('href', '#code-131049')
    expect(within(jump).getByRole('link', { name: 'Plan ended' })).toHaveAttribute('href', '#plan-ended')
    expect(main).toHaveTextContent(/A few failures are normal; most failing means something needs fixing/)
    expect(main).toHaveTextContent(/Under Meta’s current pricing, Meta charges for messages that are delivered/)
    expect(within(main).getByRole('heading', { level: 3, name: /131026/ })).toHaveTextContent("The number isn't on WhatsApp")
    // How to send again (there is no resend button for every message), and who acts.
    expect(main).toHaveTextContent(/press Retry as a new message/)
    expect(main).toHaveTextContent(/For a campaign, make a new campaign for those contacts/)
    expect(document.getElementById('code-131009')).toHaveTextContent(/Who can fix itYou and UpChatz/)
    expect(document.getElementById('code-131049')).toHaveTextContent(/Who can fix itNobody: wait/)
    // Aliases keep their anchors, but only main codes get a chip on phones.
    expect(document.getElementById('code-368')).not.toBeNull()
    expect(within(jump).queryByRole('link', { name: '1' })).toBeNull()
  })

  it('warns not to pay Meta before connecting, and explains a payment that went missing without promising a refund', async () => {
    const payment = await renderGuide(guideBySlug('meta-payment-method')!)
    const main = screen.getByRole('main')
    expect(main).toHaveTextContent(/Warning: Don’t pay before you connect/)
    const section = document.getElementById('paid-twice')!.closest('section')!
    expect(section).toHaveTextContent(/UPI transaction number/)
    expect(section).toHaveTextContent(/Meta’s pages don’t describe refunds/)
    expect(section.textContent).not.toMatch(/₹\s?\d|will be refunded|we refund/i)
    payment.unmount()
    for (const slug of ['meta-business-portfolio', 'connect-whatsapp-number']) {
      const view = await renderGuide(guideBySlug(slug)!)
      expect(screen.getByRole('main'), slug).toHaveTextContent(/Pay only when Meta asks while you connect/)
      view.unmount()
    }
  })

  it('never says the app keeps working on a connected number, nor calls the trial free', async () => {
    for (const guide of helpGuides) {
      const view = await renderGuide(guide)
      const text = screen.getByRole('main').textContent ?? ''
      expect(text, guide.slug).not.toMatch(/coexist/i)
      expect(text, guide.slug).not.toMatch(/keep(s)? (using )?the (WhatsApp Business )?app (on|with) (the same|your connected)/i)
      expect(text, guide.slug).not.toMatch(/free trial|trial (is )?free|being written/i)
      view.unmount()
    }
  })

  it('shows the not-found page, marked noindex, for an unknown help address', async () => {
    render(<HelpApp pathname={`${base}help/no-such-guide/`} />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('This page doesn’t exist')
    expect(document.head.querySelector('meta[name="robots"]')).toHaveAttribute('content', 'noindex')
  })

  it('opens the topic menu and the search on phones from the header, and closes them with Escape', async () => {
    const user = userEvent.setup()
    await renderGuide(guideBySlug('create-upchatz-account')!)

    const menuButton = screen.getByRole('button', { name: 'Menu' })
    expect(menuButton).toHaveAttribute('aria-expanded', 'false')
    await user.click(menuButton)
    expect(menuButton).toHaveAttribute('aria-expanded', 'true')
    const panel = document.getElementById('help-menu-panel')!
    expect(within(panel).getByRole('link', { name: 'Create your account' })).toHaveAttribute('aria-current', 'page')
    expect(within(panel).getByRole('link', { name: 'Connect it to UpChatz' })).toHaveAttribute('href', helpHref('connect-whatsapp-number'))
    expect(within(panel).getByRole('link', { name: 'Log in' })).toHaveAttribute('href', site.links.login)
    await user.keyboard('{Escape}')
    expect(document.getElementById('help-menu-panel')).toBeNull()
    expect(menuButton).toHaveFocus()

    await user.click(screen.getByRole('button', { name: 'Search the guides' }))
    const searchPanel = document.getElementById('help-search-panel')!
    expect(within(searchPanel).getByRole('combobox')).toHaveFocus()
  })
})

describe('help search box', () => {
  it('lists results as the reader types and opens one with the keyboard', async () => {
    const user = userEvent.setup()
    const go = vi.spyOn(helpNavigation, 'go').mockImplementation(() => {})
    render(<App path={`${base}help/`} />)
    const box = await screen.findByRole('combobox', { name: 'Search the help centre' })

    await user.type(box, 'password')
    expect(box).toHaveAttribute('aria-expanded', 'true')
    const list = screen.getByRole('listbox', { name: 'Search results' })
    const options = within(list).getAllByRole('option')
    expect(options[0]).toHaveTextContent('Create your account')
    expect(screen.getByRole('status')).toHaveTextContent(/guides? found/)

    await user.keyboard('{ArrowDown}')
    expect(box).toHaveAttribute('aria-activedescendant', options[0].id)
    expect(options[0]).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{ArrowUp}')
    expect(box).toHaveAttribute('aria-activedescendant', options[options.length - 1].id)
    await user.keyboard('{ArrowDown}{Enter}')
    expect(go).toHaveBeenCalledWith(options[0].getAttribute('href'))
    expect(options[0].getAttribute('href')).toMatch(/^\/?.*help\/create-upchatz-account\//)

    await user.keyboard('{Escape}')
    expect(box).toHaveAttribute('aria-expanded', 'false')
    expect(box).toHaveValue('password')
    await user.keyboard('{Escape}')
    expect(box).toHaveValue('')
  })

  it('opens the first result on Enter, and says so when nothing matches', async () => {
    const user = userEvent.setup()
    const go = vi.spyOn(helpNavigation, 'go').mockImplementation(() => {})
    render(<App path={`${base}help/`} />)
    const box = await screen.findByRole('combobox', { name: 'Search the help centre' })

    await user.type(box, 'card{Enter}')
    expect(go).toHaveBeenCalledWith(expect.stringMatching(new RegExp(`^${helpHref('meta-payment-method')}`)))

    await user.clear(box)
    await user.type(box, 'qwertyuiop')
    expect(screen.getByText(/No guides match “qwertyuiop”/)).toBeInTheDocument()
  })
})

function escape(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

