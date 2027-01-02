import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { FAILURE_GUIDE_SLUG, FAILURE_PAGES, OTHER_CODE_ANCHOR } from '../../components/app/whatsapp/failureCodes'
import { helpHref } from '../../config/site'
import { failureSections, metaCodesOf, pageOf } from './failedMessages'
import HelpApp from './HelpApp'
import { childGuides, guideBySlug, movedTarget, type HelpGuide } from './registry'

afterEach(() => {
  window.history.replaceState(null, '', '/')
  document.head.querySelectorAll('link[rel="canonical"], meta[property="og:url"]').forEach((tag) => tag.remove())
})

/** Renders a guide and waits for its lazily loaded text. */
async function renderGuide(guide: HelpGuide) {
  window.history.replaceState(null, '', helpHref(guide.slug))
  const view = render(<HelpApp pathname={helpHref(guide.slug)} />)
  await screen.findByRole('heading', { level: 2, name: guide.headings[0].title })
  return view
}

describe('the failed-message guide, split by cause', () => {
  it('keeps every old anchor on the overview, next to the link to its new page', async () => {
    const overview = guideBySlug(FAILURE_GUIDE_SLUG)!
    await renderGuide(overview)
    const ids = Object.keys(overview.moved ?? {})
    expect(ids.length).toBeGreaterThan(50)
    for (const id of ids) {
      const target = document.getElementById(id)
      expect(target, id).not.toBeNull()
      const [pageLink] = within(target!.closest('li')!).getAllByRole('link')
      expect(pageLink, id).toHaveAttribute('href', helpHref(movedTarget(overview, id)!.slug))
    }
    expect(document.getElementById(OTHER_CODE_ANCHOR)).not.toBeNull()

    // The finder's plain links go straight to the card on its page, without JavaScript.
    const finder = screen.getByRole('navigation', { name: 'Find your code' })
    expect(within(finder).getByRole('link', { name: '131049' })).toHaveAttribute(
      'href',
      helpHref(FAILURE_PAGES['marketing-rules'], 'code-131049'),
    )
    expect(within(finder).getByRole('link', { name: 'Plan ended' })).toHaveAttribute(
      'href',
      helpHref(FAILURE_PAGES['stopped-by-upchatz'], 'plan-ended'),
    )
    expect(within(finder).getByRole('link', { name: 'My code isn’t listed' })).toHaveAttribute('href', `#${OTHER_CODE_ANCHOR}`)
    // Only main codes and long ones get a chip.
    expect(within(finder).queryByRole('link', { name: '1' })).toBeNull()
    const main = screen.getByRole('main')
    expect(main).toHaveTextContent(/press Retry as a new message/)
    expect(main).toHaveTextContent(/Under Meta’s current pricing, Meta charges for messages that are delivered/)
  })

  it('puts each card’s group heading on its own page only', () => {
    const pageSlugs = Object.values(FAILURE_PAGES)
    for (const section of failureSections) {
      const withGroup = pageSlugs.filter((slug) => guideBySlug(slug)!.headings.some((heading) => heading.id === section.group))
      expect(withGroup, section.anchor).toEqual([pageOf(section)])
    }
  })

  it('shows every card on the page of its cause, with an anchor for each of Meta’s codes', async () => {
    const pages = childGuides(FAILURE_GUIDE_SLUG)
    expect(pages.map((page) => page.slug)).toEqual(Object.values(FAILURE_PAGES).filter((slug) => slug !== FAILURE_GUIDE_SLUG))
    for (const page of pages) {
      const view = await renderGuide(page)
      const sections = failureSections.filter((section) => pageOf(section) === page.slug)
      expect(sections.length, page.slug).toBeGreaterThan(0)
      for (const section of sections) {
        expect(document.getElementById(section.anchor), section.anchor).not.toBeNull()
        for (const code of metaCodesOf(section.anchor)) expect(document.getElementById(`code-${code}`), code).not.toBeNull()
      }
      // No card renders on the wrong page.
      for (const other of failureSections.filter((section) => pageOf(section) !== page.slug)) {
        expect(document.getElementById(other.anchor), `${other.anchor} on ${page.slug}`).toBeNull()
      }
      expect(within(screen.getByRole('main')).getByRole('link', { name: 'the list of all codes' })).toHaveAttribute(
        'href',
        helpHref(FAILURE_GUIDE_SLUG, 'find-your-code'),
      )
      view.unmount()
    }
  })
})
