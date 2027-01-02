import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { helpHref, site } from '../../config/site'
import { helpNavigation } from './components/context'
import HelpApp from './HelpApp'
import { childGuides, guideBySlug, guideLabel, helpGuides, helpRouteFor, movedTarget, neighbours, topicById, type HelpGuide } from './registry'
import { guideMeta } from './seo'
import { setupProblems } from './setupProblems'
import { FAILURE_GUIDE_SLUG, FAILURE_PAGES, failureCodes, failureHelpAnchor, failureHelpSlug, OTHER_CODE_ANCHOR } from '../../components/app/whatsapp/failureCodes'
import { DEVELOPER_API_ERRORS } from '../../config/developerApiErrors'
import { LEGACY_HELP_ANCHORS, linkableAnchors } from './legacyHelpAnchors'

const base = import.meta.env.BASE_URL
const published = helpGuides.filter((guide) => guide.status === 'published')

afterEach(() => {
  window.history.replaceState(null, '', '/')
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
  vi.restoreAllMocks()
})

/** Renders a guide and waits for its lazily loaded text. */
async function renderGuide(guide: HelpGuide, hash?: string) {
  // Links to landing sections depend on the current address, as in the browser.
  window.history.replaceState(null, '', helpHref(guide.slug, hash))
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
    // The menu lists every guide, the pages of a split guide under its main page, in sections that fold:
    // only the current page's section is open.
    const menu = screen.getAllByRole('navigation', { name: 'Help topics' })[0]
    // By address rather than by role: role queries on every guide page for every guide are slow.
    const links = new Map([...menu.querySelectorAll<HTMLAnchorElement>('a[href]')].map((link) => [link.getAttribute('href'), link] as const))
    for (const item of helpGuides) {
      const link = links.get(helpHref(item.slug))
      expect(link, item.slug).toHaveTextContent(guideLabel(item))
      if (item === guide) expect(link).toHaveAttribute('aria-current', 'page')
      else expect(link).not.toHaveAttribute('aria-current')
      if (item.parent) expect(link!.closest('ul'), item.slug).toHaveAttribute('aria-label', `${guideLabel(guideBySlug(item.parent)!)}: pages`)
    }
    const open = [...menu.querySelectorAll('details')].filter((details) => details.open)
    expect(open.map((details) => details.querySelector('summary')!.textContent)).toEqual([topicById(guide.topic).title])
    expect(open[0]).toContainElement(links.get(helpHref(guide.slug))!)
    // A page of a split guide names its main page in the breadcrumb, and says who it is for.
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' })
    if (guide.parent) expect(within(crumbs).getByRole('link', { name: guideLabel(guideBySlug(guide.parent)!) })).toHaveAttribute('href', helpHref(guide.parent))
    else expect(within(crumbs).getAllByRole('link')).toHaveLength(2)
    if (guide.audience) expect(screen.getByRole('main')).toHaveTextContent(`Written for ${guide.audience}.`)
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
        // A link goes straight to the page its anchor is on now (headings, code sections and `#code-368`
        // on the failed-message pages, `#error-<code>` on the API's error page), never through a moved anchor.
        if (route.kind === 'guide') expect(linkableAnchors(route.guide.slug), href).toContain(hash)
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

  it('gives every code the dashboard links to a section on the page it links to', async () => {
    // Render each of the guide's pages once, then check every code's link target on it.
    for (const slug of Object.values(FAILURE_PAGES)) {
      const view = await renderGuide(guideBySlug(slug)!)
      for (const entry of failureCodes) {
        for (const code of entry.codes) {
          if (failureHelpSlug(code) !== slug) continue
          // The anchor the dashboard links to, and `#code-<code>` for each of Meta's numbered codes.
          expect(document.getElementById(failureHelpAnchor(code)), code).not.toBeNull()
          if (/^\d+$/.test(code)) expect(document.getElementById(`code-${code}`), code).not.toBeNull()
        }
      }
      view.unmount()
    }
    const overview = await renderGuide(guideBySlug(FAILURE_GUIDE_SLUG)!)
    let main = screen.getByRole('main')
    expect(document.getElementById(OTHER_CODE_ANCHOR)?.closest('section')).toHaveTextContent(site.email.support)
    // The code finder works without JavaScript: plain links to each code on the page of its cause.
    const finder = within(main).getByRole('navigation', { name: 'Find your code' })
    expect(within(finder).getByRole('link', { name: '131049' })).toHaveAttribute('href', helpHref(FAILURE_PAGES['marketing-rules'], 'code-131049'))
    expect(within(finder).getByRole('link', { name: 'Plan ended' })).toHaveAttribute('href', helpHref(FAILURE_PAGES['stopped-by-upchatz'], 'plan-ended'))
    expect(within(finder).queryByRole('link', { name: '1' })).toBeNull()
    expect(main).toHaveTextContent(/A few failures are normal; most failing means something needs fixing/)
    expect(main).toHaveTextContent(/Under Meta’s current pricing, Meta charges for messages that are delivered/)
    // How to send again (there is no resend button for every message).
    expect(main).toHaveTextContent(/press Retry as a new message/)
    expect(main).toHaveTextContent(/For a campaign, make a new campaign for those contacts/)
    overview.unmount()

    const customer = await renderGuide(guideBySlug(FAILURE_PAGES.customer)!)
    main = screen.getByRole('main')
    expect(within(main).getByRole('heading', { level: 3, name: /131026/ })).toHaveTextContent("The number isn't on WhatsApp")
    customer.unmount()
    const template = await renderGuide(guideBySlug(FAILURE_PAGES.template)!)
    expect(document.getElementById('code-131009')).toHaveTextContent(/Who can fix itYou and UpChatz/)
    template.unmount()
    const marketing = await renderGuide(guideBySlug(FAILURE_PAGES['marketing-rules'])!)
    expect(document.getElementById('code-131049')).toHaveTextContent(/Who can fix itNobody: wait/)
    marketing.unmount()
    // Codes sharing a card keep their own anchors.
    await renderGuide(guideBySlug(FAILURE_PAGES.account)!)
    expect(document.getElementById('code-368')).not.toBeNull()
  })

  it('lands every address and anchor from before the split (bd5fe15) on its text, with or without JavaScript', async () => {
    const replace = vi.spyOn(helpNavigation, 'replace').mockImplementation(() => {})
    // Without JavaScript: the old page still has an element with each old id, the section itself or a
    // target beside the link to its new page.
    const targets = new Map<string, Set<string>>()
    for (const [slug, ids] of Object.entries(LEGACY_HELP_ANCHORS)) {
      const guide = guideBySlug(slug)!
      const view = await renderGuide(guide)
      for (const id of ids) {
        expect(document.getElementById(id), `${slug}#${id}`).not.toBeNull()
        const target = movedTarget(guide, id)
        if (!target) continue
        if (!targets.has(target.slug)) targets.set(target.slug, new Set())
        targets.get(target.slug)!.add(target.hash)
        // A moved anchor sits next to a link to its new page.
        const links = [...(document.getElementById(id)!.closest('li')?.querySelectorAll('a[href]') ?? [])].map((link) => link.getAttribute('href'))
        expect(links, `${slug}#${id}`).toContain(helpHref(target.slug))
      }
      view.unmount()
    }
    // The new pages have the moved sections under the same ids.
    for (const [slug, ids] of targets) {
      const view = await renderGuide(guideBySlug(slug)!)
      for (const id of ids) expect(document.getElementById(id), `${slug}#${id}`).not.toBeNull()
      view.unmount()
    }
    expect(replace).not.toHaveBeenCalled()

    // With JavaScript: an old anchor forwards to its new page, on load and when the hash changes.
    const developer = guideBySlug('developer-api')!
    const view = await renderGuide(developer, 'send')
    expect(replace).toHaveBeenCalledWith(helpHref('api-send-message', 'send'))
    window.location.hash = 'key-leaked'
    window.dispatchEvent(new HashChangeEvent('hashchange'))
    expect(replace).toHaveBeenLastCalledWith(helpHref('api-key-security', 'key-leaked'))
    view.unmount()
    replace.mockClear()
    const failed = await renderGuide(guideBySlug(FAILURE_GUIDE_SLUG)!, 'code-368')
    expect(replace).toHaveBeenCalledWith(helpHref(FAILURE_PAGES.account, 'code-368'))
    failed.unmount()
    replace.mockClear()
    // Anchors that are still on the page don't move.
    await renderGuide(guideBySlug(FAILURE_GUIDE_SLUG)!, OTHER_CODE_ANCHOR)
    expect(replace).not.toHaveBeenCalled()
  })

  it('gives every API error code an entry to link to', async () => {
    await renderGuide(guideBySlug('api-error-codes')!)
    for (const error of DEVELOPER_API_ERRORS) {
      const entry = document.getElementById(`error-${error.code}`)
      expect(entry, error.code).not.toBeNull()
      expect(entry, error.code).toHaveTextContent(error.code)
    }
  })

  it('lists the pages of the developer guide on its overview, in order', async () => {
    await renderGuide(guideBySlug('developer-api')!)
    const section = document.getElementById('pages')!.closest('section')!
    const pages = childGuides('developer-api').map((page) => helpHref(page.slug))
    const links = within(section).getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(links.filter((href) => pages.includes(href!))).toEqual(pages)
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

