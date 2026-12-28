import { afterEach, describe, expect, it } from 'vitest'
import { isLandingPath, legalReady, metaFees, sectionHref, site } from './site'

// Tests run with the default deploy base, `/`.

afterEach(() => {
  window.history.replaceState(null, '', '/')
})

describe('sectionHref', () => {
  it('is an in-page anchor on the landing page', () => {
    expect(sectionHref('faq', '/')).toBe('#faq')
    expect(sectionHref('faq', '/index.html')).toBe('#faq')
  })

  it('points back to the landing page from other pages', () => {
    expect(sectionHref('faq', '/privacy/')).toBe('/#faq')
    expect(sectionHref('pricing', '/contact')).toBe('/#pricing')
  })

  it('reads the current location by default', () => {
    window.history.replaceState(null, '', '/terms/')
    expect(isLandingPath()).toBe(false)
    expect(sectionHref('product')).toBe('/#product')

    window.history.replaceState(null, '', '/')
    expect(isLandingPath()).toBe(true)
    expect(sectionHref('product')).toBe('#product')
  })
})

describe('site config', () => {
  it('builds page links from the deploy base', () => {
    expect(site.links.privacy).toBe('/privacy/')
    expect(site.links.terms).toBe('/terms/')
    expect(site.links.contact).toBe('/contact/')
  })

  it('is legally ready: every legal detail is filled in', () => {
    expect(site.legal.entityName).toBe('Critictech Solutions Private Limited')
    expect(legalReady).toBe(true)
  })
})

describe('metaFees', () => {
  // Shown on the landing page, the pricing calculator (and its FAQ JSON-LD), the help centre, Home,
  // the setup checklist, the connect dialog and the Meta spend report: keep it as hedged as Meta's pages.
  it('hedges what Meta may do without a payment method', () => {
    expect(metaFees.billedByMeta).toContain('Meta may stop delivering your messages, and under some of Meta’s rules replies too')
    expect(metaFees.billedByMeta).not.toMatch(/stops delivering|replies included/)
  })
})
