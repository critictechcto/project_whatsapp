import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { helpHref, isHelpPath, site } from '../../config/site'
import { extraPages } from '../../entry-server'
import { articleSlugs } from './articles'
import {
  childGuides,
  formatCheckedDate,
  guideBySlug,
  guidesInTopic,
  helpGuides,
  helpRouteFor,
  helpTopics,
  mainGuidesInTopic,
  movedTarget,
  neighbours,
} from './registry'
import { searchHelp } from './search'
import { guideJsonLd, helpHomeJsonLd, helpPrerenderPages } from './seo'
import { setupProblemGroups, setupProblems } from './setupProblems'
import {
  FAILURE_GUIDE_SLUG,
  FAILURE_PAGES,
  failureCodes,
  failureHelpAnchor,
  failureHelpSlug,
  OTHER_CODE_ANCHOR,
} from '../../components/app/whatsapp/failureCodes'
import { DEVELOPER_API_ERRORS } from '../../config/developerApiErrors'
import { failureSections, pageOf } from './failedMessages'
import { LEGACY_HELP_ANCHORS, linkableAnchors } from './legacyHelpAnchors'

const base = import.meta.env.BASE_URL
const published = helpGuides.filter((guide) => guide.status === 'published')
const drafts = helpGuides.filter((guide) => guide.status === 'draft')

describe('help registry', () => {
  it('lists all 30 pages with unique, flat addresses', () => {
    // 16 guides kept whole, the developer guide in 7 pages and the failed-message guide in 7.
    expect(helpGuides).toHaveLength(30)
    const slugs = helpGuides.map((guide) => guide.slug)
    expect(new Set(slugs).size).toBe(slugs.length)
    for (const slug of slugs) expect(slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/)
  })

  it('keeps every guide in a known topic, and the guides of each topic together in reading order', () => {
    const order = helpTopics.flatMap((topic) => guidesInTopic(topic.id))
    expect(order).toEqual(helpGuides)
    for (const topic of helpTopics) expect(guidesInTopic(topic.id).length).toBeGreaterThan(0)
  })

  it('has a content file for every guide, and every guide is published', () => {
    expect([...articleSlugs].sort()).toEqual(helpGuides.map((guide) => guide.slug).sort())
    expect(drafts).toEqual([])
  })

  it('gives published guides a last-checked date and headings, and drafts neither', () => {
    for (const guide of published) {
      expect(formatCheckedDate(guide.lastChecked!)).toMatch(/^\d{1,2} [A-Z][a-z]+ \d{4}$/)
      expect(guide.headings.length).toBeGreaterThan(0)
      const ids = guide.headings.map((heading) => heading.id)
      expect(new Set(ids).size).toBe(ids.length)
    }
    for (const guide of drafts) {
      expect(guide.lastChecked).toBeUndefined()
      expect(guide.headings).toEqual([])
    }
  })

  it('formats dates without the clock or the locale', () => {
    expect(formatCheckedDate('2026-12-25')).toBe('25 December 2026')
    expect(formatCheckedDate('2027-01-05')).toBe('5 January 2027')
  })

  it('orders Previous and Next by the registry', () => {
    helpGuides.forEach((guide, index) => {
      const { previous, next } = neighbours(guide.slug)
      expect(previous).toBe(helpGuides[index - 1] ?? null)
      expect(next).toBe(helpGuides[index + 1] ?? null)
    })
  })
})

describe('split guides', () => {
  const mains = helpGuides.filter((guide) => childGuides(guide.slug).length > 0)

  it('has two split guides: the developer API and the failed-message guide', () => {
    expect(mains.map((guide) => guide.slug)).toEqual(['developer-api', FAILURE_GUIDE_SLUG])
  })

  it('keeps each group together: its main page first, then its pages in the same topic', () => {
    for (const guide of helpGuides.filter((item) => item.parent)) {
      const main = guideBySlug(guide.parent!)
      expect(main, guide.slug).toBeDefined()
      expect(main!.parent, guide.slug).toBeUndefined()
      expect(guide.topic, guide.slug).toBe(main!.topic)
    }
    for (const main of mains) {
      const start = helpGuides.indexOf(main)
      const pages = childGuides(main.slug)
      expect(helpGuides.slice(start + 1, start + 1 + pages.length)).toEqual(pages)
      // So Previous and Next walk through the group in order.
      pages.forEach((page, index) => expect(neighbours(page.slug).previous).toBe(index === 0 ? main : pages[index - 1]))
    }
  })

  it('lists main guides first in every topic, with no group split across topics', () => {
    for (const topic of helpTopics) {
      expect(mainGuidesInTopic(topic.id).length, topic.id).toBeGreaterThan(0)
      for (const guide of guidesInTopic(topic.id)) if (guide.parent) expect(mainGuidesInTopic(topic.id).map((item) => item.slug)).toContain(guide.parent)
    }
  })

  it('moves anchors only to pages of the same group, and never an anchor the page still has', () => {
    for (const guide of helpGuides) {
      for (const id of Object.keys(guide.moved ?? {})) {
        const target = movedTarget(guide, id)!
        expect(childGuides(guide.slug).map((page) => page.slug), `${guide.slug}#${id}`).toContain(target.slug)
        expect(linkableAnchors(guide.slug), `${guide.slug}#${id}`).not.toContain(id)
        expect(linkableAnchors(target.slug), `${guide.slug}#${id} → ${target.slug}#${target.hash}`).toContain(target.hash)
      }
    }
  })

  it('still has every address and anchor from before the split (bd5fe15), on its page or where it moved', () => {
    let count = 0
    for (const [slug, ids] of Object.entries(LEGACY_HELP_ANCHORS)) {
      const guide = guideBySlug(slug)
      expect(guide, slug).toBeDefined()
      for (const id of ids) {
        count += 1
        const target = movedTarget(guide!, id)
        if (target) expect(linkableAnchors(target.slug), `${slug}#${id} → ${target.slug}#${target.hash}`).toContain(target.hash)
        else expect(linkableAnchors(slug), `${slug}#${id}`).toContain(id)
      }
    }
    expect(Object.keys(LEGACY_HELP_ANCHORS)).toHaveLength(18)
    expect(count).toBe(177)
  })

  it('names the main page in a page’s breadcrumb data', () => {
    const crumbs = guideJsonLd(guideBySlug('api-send-message')!, 'https://upchatz.com/').find((item) => item['@type'] === 'BreadcrumbList') as {
      itemListElement: { name: string; item?: string }[]
    }
    expect(crumbs.itemListElement.map((item) => item.name)).toEqual(['Help Centre', 'Developer API', 'API overview', 'Send a message'])
    expect(crumbs.itemListElement[2].item).toBe('https://upchatz.com/help/developer-api/')
  })

  it('says who each developer API page is for', () => {
    for (const guide of [guideBySlug('developer-api')!, ...childGuides('developer-api')]) {
      expect(guide.topic).toBe('developer-api')
      expect(guide.audience, guide.slug).toMatch(/^(the business owner|your developer)/)
    }
  })

  it('knows each API error code once, and finds the error page by a code', () => {
    const codes = DEVELOPER_API_ERRORS.map((error) => error.code)
    expect(new Set(codes).size).toBe(codes.length)
    expect(searchHelp('invalid_phone')[0]?.guide.slug).toBe('api-error-codes')
    expect(searchHelp('daily_limit_reached').map((result) => result.guide.slug)).toContain('api-error-codes')
  })
})

describe('help addresses', () => {
  it('links to the help centre from config/site.ts', () => {
    expect(site.links.help).toBe(`${base}help/`)
    expect(helpHref('create-upchatz-account', 'confirm-email')).toBe(`${base}help/create-upchatz-account/#confirm-email`)
    expect(isHelpPath(`${base}help`)).toBe(true)
    expect(isHelpPath(`${base}help/anything/`)).toBe(true)
    expect(isHelpPath(`${base}helpful/`)).toBe(false)
    expect(isHelpPath(base)).toBe(false)
  })

  it('routes the home page and every guide, with or without a trailing slash or index.html', () => {
    for (const home of [`${base}help`, `${base}help/`, `${base}help/index.html`]) {
      expect(helpRouteFor(home)).toEqual({ kind: 'home' })
    }
    for (const guide of helpGuides) {
      for (const pathname of [helpHref(guide.slug), helpHref(guide.slug).replace(/\/$/, ''), `${helpHref(guide.slug)}index.html`]) {
        expect(helpRouteFor(pathname)).toEqual({ kind: 'guide', guide })
      }
    }
  })

  it('sends unknown help addresses to the not-found page', () => {
    for (const pathname of [`${base}help/no-such-guide/`, `${base}help/create-upchatz-account/extra/`, `${base}help/HOW-SETUP-WORKS/`]) {
      expect(helpRouteFor(pathname)).toEqual({ kind: 'not-found' })
    }
  })

  it('prerenders the help home and every guide, drafts marked noindex', () => {
    const pages = extraPages.filter((page) => page.path.startsWith('help/'))
    expect(pages.map((page) => page.pathname)).toEqual([`${base}help/`, ...helpGuides.map((guide) => helpHref(guide.slug))])
    for (const page of helpPrerenderPages()) {
      const guide = helpGuides.find((item) => page.path === `help/${item.slug}/`)
      expect(page.noindex).toBe(guide ? guide.status === 'draft' : false)
    }
  })

  it('lists the help home and published guides in the sitemap, and no draft', () => {
    const sitemap = readFileSync(path.resolve(__dirname, '../../../public/sitemap.xml'), 'utf8')
    const locs = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map((match) => match[1])
    expect(locs).toContain('https://upchatz.com/help/')
    for (const guide of published) expect(locs).toContain(`https://upchatz.com/help/${guide.slug}/`)
    for (const guide of drafts) expect(locs).not.toContain(`https://upchatz.com/help/${guide.slug}/`)
  })
})

describe('help head tags and structured data', () => {
  const FREE_TRIAL = /free trial|trial (is )?free|\d+[- ]day free|no card/i

  it.each(helpPrerenderPages().map((page) => [page.path, page] as const))('%s fits in search results', (_, page) => {
    expect(page.title.length).toBeLessThanOrEqual(60)
    expect(page.description.length).toBeGreaterThan(50)
    expect(page.description.length).toBeLessThanOrEqual(155)
  })

  it('never calls the trial free, names no price and claims nothing from Meta', () => {
    const text = JSON.stringify([helpGuides, helpTopics, helpPrerenderPages().map((page) => page.jsonLd('https://upchatz.com/'))])
    expect(text).not.toMatch(FREE_TRIAL)
    expect(text).not.toMatch(/₹\s?\d|\d+-day trial|\d+% off/)
    expect(text).not.toMatch(/Meta[- ]approved|partner|certified|endorsed/i)
  })

  it('gives each guide a breadcrumb, and an article only once written', () => {
    for (const guide of helpGuides) {
      const data = guideJsonLd(guide, 'https://upchatz.com/')
      const types = data.map((item) => item['@type'])
      expect(types).toContain('BreadcrumbList')
      expect(types.includes('TechArticle')).toBe(guide.status === 'published')
    }
    const [article] = guideJsonLd(published[0], 'https://upchatz.com/')
    expect(article).toMatchObject({ url: `https://upchatz.com/help/${published[0].slug}/`, dateModified: published[0].lastChecked })
    expect(helpHomeJsonLd('https://upchatz.com/')[0]).toMatchObject({ '@type': 'CollectionPage', url: 'https://upchatz.com/help/' })
  })

  it('gives the problems guide FAQ data made of the same questions and answers it shows', () => {
    const faq = guideJsonLd(helpGuides.find((guide) => guide.slug === 'setup-problems')!, 'https://upchatz.com/').find(
      (item) => item['@type'] === 'FAQPage',
    ) as { mainEntity: { name: string; acceptedAnswer: { text: string } }[] }
    expect(faq.mainEntity.map((item) => [item.name, item.acceptedAnswer.text])).toEqual(
      setupProblems.map((item) => [item.question, item.answer]),
    )
    const headings = helpGuides.find((guide) => guide.slug === 'setup-problems')!.headings.map((heading) => heading.id)
    for (const group of setupProblemGroups) expect(headings).toContain(group.id)
    for (const guide of helpGuides.filter((item) => item.slug !== 'setup-problems')) {
      expect(guideJsonLd(guide, 'https://upchatz.com/').some((item) => item['@type'] === 'FAQPage')).toBe(false)
    }
  })
})

describe('help search', () => {
  const top = (query: string) => searchHelp(query)[0]?.guide.slug
  const found = (query: string) => searchHelp(query).map((result) => result.guide.slug)

  it('finds the account guide by a beginner’s words', () => {
    expect(top('password')).toBe('create-upchatz-account')
    expect(top('email')).toBe('create-upchatz-account')
    expect(top('forgot password')).toBe('create-upchatz-account')
    expect(top('how do I sign up?')).toBe('create-upchatz-account')
    expect(top('confirm my email')).toBe('create-upchatz-account')
    expect(found('verify')).toContain('create-upchatz-account')
  })

  it('finds the other guides by the words beginners use', () => {
    expect(found('OTP')).toEqual(expect.arrayContaining(['choose-phone-number', 'connect-whatsapp-number']))
    expect(top('card')).toBe('meta-payment-method')
    expect(found('verify')).toContain('meta-business-verification')
    expect(top('business manager')).toBe('meta-business-portfolio')
    expect(top('auto-pay')).toBe('upchatz-trial-and-plans')
    expect(found('UPI')).toEqual(expect.arrayContaining(['meta-payment-method', 'upchatz-trial-and-plans']))
    expect(top('PIN')).toBe('setup-problems')
    expect(top('delete my account')).toBe('number-already-on-whatsapp')
    expect(top('display name rejected')).toBe('whatsapp-display-name')
  })

  it('finds every guide by its own title', () => {
    for (const guide of helpGuides) expect(found(guide.title)).toContain(guide.slug)
  })

  it('points at the matching heading of a written guide', () => {
    const [result] = searchHelp('confirm email')
    expect(result.heading?.id).toBe('confirm-email')
    expect(result.href).toBe(helpHref('create-upchatz-account', 'confirm-email'))
  })

  it('returns nothing for an empty query, and something for a partly matching one', () => {
    expect(searchHelp('')).toEqual([])
    expect(searchHelp('   ')).toEqual([])
    expect(searchHelp('password xyzzy').map((result) => result.guide.slug)).toContain('create-upchatz-account')
  })
})

describe('failed message guide', () => {
  const found = (query: string) => searchHelp(query).map((result) => result.guide.slug)
  const overview = guideBySlug(FAILURE_GUIDE_SLUG)!
  const pages = childGuides(FAILURE_GUIDE_SLUG)
  const sectionAnchors = failureSections.map((section) => section.anchor)

  it('is published under Grow and fix: an overview with the code finder, then a page per cause', () => {
    expect(overview.topic).toBe('grow-and-fix')
    expect(overview.status).toBe('published')
    expect(overview.headings.map((heading) => heading.id)).toEqual(expect.arrayContaining(['find-your-code', OTHER_CODE_ANCHOR]))
    expect(pages.map((page) => page.slug)).toEqual(Object.values(FAILURE_PAGES).filter((slug) => slug !== FAILURE_GUIDE_SLUG))
    for (const page of pages) {
      expect(page.topic, page.slug).toBe('grow-and-fix')
      expect(page.status, page.slug).toBe('published')
    }
  })

  it('has a section for every code the dashboard knows, on the page the dashboard links to', () => {
    expect(new Set(sectionAnchors).size).toBe(sectionAnchors.length)
    for (const entry of failureCodes) {
      if (entry.anchor === OTHER_CODE_ANCHOR) continue // a heading of its own on the overview: "Another code, or no code"
      const section = failureSections.find((item) => item.anchor === entry.anchor)
      expect(section, entry.codes.join(',')).toBeDefined()
      expect(pageOf(section!), entry.codes.join(',')).toBe(failureHelpSlug(entry.codes[0]))
    }
    for (const anchor of sectionAnchors) expect(failureCodes.some((entry) => entry.anchor === anchor), anchor).toBe(true)
    // Each section sits under one of its page's headings.
    for (const section of failureSections) {
      expect(guideBySlug(pageOf(section))!.headings.map((heading) => heading.id), section.anchor).toContain(section.group)
    }
    // Section ids never clash with the headings of any of the guide's pages.
    const headingIds = [overview, ...pages].flatMap((page) => page.headings.map((heading) => heading.id))
    for (const anchor of sectionAnchors) expect(headingIds).not.toContain(anchor)
  })

  it('links unknown codes to the overview’s other-code heading', () => {
    expect(failureHelpAnchor('999999')).toBe(OTHER_CODE_ANCHOR)
    expect(failureHelpSlug('999999')).toBe(FAILURE_GUIDE_SLUG)
  })

  it('is found by a code or a word from the dashboard', () => {
    expect(found('131049')).toContain(FAILURE_PAGES['marketing-rules'])
    expect(found('130472')).toContain(FAILURE_PAGES['marketing-rules'])
    expect(found('experiment')).toContain(FAILURE_PAGES['marketing-rules'])
    expect(found('not delivered')).toContain(FAILURE_GUIDE_SLUG)
    expect(searchHelp('131026')[0]?.guide.slug).toBe(FAILURE_PAGES.customer)
    expect(searchHelp('131042')[0]?.guide.slug).toBe(FAILURE_PAGES.account)
  })

  it('hedges Meta’s rules and never suggests another category for marketing', () => {
    const text = JSON.stringify(failureSections)
    expect(text).toMatch(/Under Meta’s current/)
    expect(text).not.toMatch(/(choose|pick|use|mark|label)[^.]*Utility[^.]*(instead|for marketing)/i)
  })
})
