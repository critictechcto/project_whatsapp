import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { buildDirectives, injectCsp, inlineScriptHashes, verifyCsp } from '../scripts/csp.mjs'
import { gtmId, loaderSource } from '../scripts/gtm.mjs'

// index.html as vite build emits it for VITE_BASE=/ (the only build-time substitution in it).
const template = readFileSync(path.resolve(__dirname, '../index.html'), 'utf8').replaceAll('%BASE_URL%', '/')

function policyOf(html: string) {
  return verifyCsp(html)
}

function sha256(text: string) {
  return `'sha256-${createHash('sha256').update(text, 'utf8').digest('base64')}'`
}

describe('build CSP', () => {
  it('hashes the inline script of index.html after %BASE_URL% substitution', () => {
    const inline = [...template.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((match) => match[1])
    expect(inline).toHaveLength(1)
    expect(inline[0]).toContain("('/', location.pathname")

    const html = injectCsp(template, { VITE_API_MODE: 'mock' })
    const policy = policyOf(html)
    expect(policy['script-src']).toEqual(["'self'", sha256(inline[0])])
    expect(html.indexOf('Content-Security-Policy')).toBeLessThan(html.indexOf('<style>'))
  })

  it('fails when an inline script changes after the policy was built', () => {
    const html = injectCsp(template, { VITE_API_MODE: 'mock' })
    expect(() => verifyCsp(html.replace("('/', location.pathname", "('/app/', location.pathname"))).toThrow(/no matching hash/)
    expect(() => verifyCsp(html.replace('</body>', '<script>alert(1)</script></body>'))).toThrow(/no matching hash/)
    expect(() => verifyCsp(html.replace('<body>', '<body onload="alert(1)">'))).toThrow(/event handler/)
    expect(() => verifyCsp(template)).toThrow(/one Content-Security-Policy/)
    expect(() => injectCsp(html, {})).toThrow(/already/)
  })

  it('allows no third parties in mock builds', () => {
    const policy = buildDirectives({ VITE_API_MODE: 'mock', VITE_API_URL: '', VITE_WS_URL: '' }, [])
    expect(policy['script-src']).toEqual(["'self'"])
    expect(policy['connect-src']).toEqual(["'self'"])
    expect(policy['frame-src']).toEqual(["'none'"])
    expect(policy['form-action']).toEqual(["'self'"])
    expect(policy['worker-src']).toEqual(["'self'"])
    expect(policy['object-src']).toEqual(["'none'"])
  })

  it('allows the public pricing API in mock and live builds', () => {
    const mock = buildDirectives({ VITE_API_MODE: 'mock', VITE_PRICING_API_URL: 'https://app.upchatz.com/' }, [])
    expect(mock['connect-src']).toEqual(["'self'", 'https://app.upchatz.com'])
    expect(mock['script-src']).toEqual(["'self'"])

    const live = buildDirectives(
      { VITE_API_MODE: 'live', VITE_API_URL: 'https://app.upchatz.com', VITE_PRICING_API_URL: 'https://app.upchatz.com' },
      [],
    )
    expect(live['connect-src'].filter((source) => source === 'https://app.upchatz.com')).toHaveLength(1)
    expect(() => buildDirectives({ VITE_PRICING_API_URL: 'not a url' }, [])).toThrow(/VITE_PRICING_API_URL/)
  })

  it('allows the Cashfree SDK and its sandbox and production checkout frames in live builds', () => {
    const policy = buildDirectives({ VITE_API_MODE: 'live' }, [])
    expect(policy['script-src']).toContain('https://sdk.cashfree.com')
    expect(policy['frame-src']).toEqual(
      expect.arrayContaining(['https://sdk.cashfree.com', 'https://api.cashfree.com', 'https://sandbox.cashfree.com']),
    )
    expect(policy['connect-src']).toEqual(expect.arrayContaining(['https://api.cashfree.com', 'https://sandbox.cashfree.com']))
    // The modal checkout POSTs a form into its iframe.
    expect(policy['form-action']).toEqual(["'self'", 'https://api.cashfree.com', 'https://sandbox.cashfree.com'])
  })

  it('allows Meta, Razorpay, the API, sockets and media hosts in live builds', () => {
    const policy = buildDirectives(
      {
        VITE_API_MODE: 'live',
        VITE_API_URL: 'https://api.example.com/',
        VITE_MEDIA_ORIGINS: 'https://*.digitaloceanspaces.com, https://cdn.example.com',
      },
      ["'sha256-abc'"],
    )
    expect(policy['script-src']).toEqual(["'self'", "'sha256-abc'", 'https://connect.facebook.net', 'https://checkout.razorpay.com', 'https://cdn.razorpay.com', 'https://sdk.cashfree.com'])
    expect(policy['connect-src']).toEqual(expect.arrayContaining(['https://api.example.com', 'wss://api.example.com', 'https://graph.facebook.com']))
    expect(policy['img-src']).toEqual(expect.arrayContaining(['https://*.digitaloceanspaces.com', 'https://cdn.example.com']))
    expect(policy['frame-src']).toEqual(expect.arrayContaining(['https://www.facebook.com', 'https://api.razorpay.com']))
  })

  it('rejects env values that are not origins', () => {
    expect(() => buildDirectives({ VITE_MEDIA_ORIGINS: "'unsafe-inline'" }, [])).toThrow(/VITE_MEDIA_ORIGINS/)
    expect(() => buildDirectives({ VITE_CSP_EXTRA_CONNECT: 'https://x.com/path' }, [])).toThrow(/VITE_CSP_EXTRA_CONNECT/)
    expect(() => buildDirectives({ VITE_API_URL: 'not a url' }, [])).toThrow(/VITE_API_URL/)
  })

  it('allows Google Tag Manager and GA4 only when VITE_GTM_ID is set and the build is not app-only', () => {
    const off = buildDirectives({ VITE_API_MODE: 'mock' }, [])
    const on = buildDirectives({ VITE_API_MODE: 'mock', VITE_GTM_ID: 'GTM-PD8CNKTR' }, [])
    const appOnly = buildDirectives({ VITE_API_MODE: 'live', VITE_APP_ONLY: 'true', VITE_GTM_ID: 'GTM-PD8CNKTR' }, [])
    expect(off['script-src']).toEqual(["'self'"])
    expect(on['script-src']).toEqual(["'self'", 'https://www.googletagmanager.com'])
    expect(on['connect-src']).toEqual(["'self'", 'https://www.googletagmanager.com', 'https://*.google-analytics.com', 'https://*.analytics.google.com', 'https://www.google.com'])
    expect(on['img-src']).toEqual(["'self'", 'data:', 'blob:', 'https://www.googletagmanager.com', 'https://*.google-analytics.com', 'https://www.google.com'])
    expect(on['frame-src']).toEqual(["'none'"])
    expect(on['script-src']).not.toContain("'unsafe-eval'")
    for (const directive of ['script-src', 'connect-src', 'img-src']) {
      expect(appOnly[directive].join(' ')).not.toMatch(/google/)
    }
    expect(() => buildDirectives({ VITE_GTM_ID: 'GTM-1"><script>' }, [])).toThrow(/VITE_GTM_ID/)
  })

  it('loads GTM after the page, never on /app paths', () => {
    expect(gtmId({ VITE_GTM_ID: ' GTM-PD8CNKTR ' })).toBe('GTM-PD8CNKTR')
    expect(gtmId({ VITE_GTM_ID: '' })).toBe('')
    expect(gtmId({ VITE_GTM_ID: 'GTM-PD8CNKTR', VITE_APP_ONLY: 'true' })).toBe('')

    const run = (pathname: string, readyState = 'loading') => {
      const appended: { src: string; async: boolean }[] = []
      const listeners: Record<string, () => void> = {}
      const w = { location: { pathname }, dataLayer: undefined as unknown[] | undefined, addEventListener: (type: string, fn: () => void) => (listeners[type] = fn) }
      const d = { readyState, createElement: () => ({ src: '', async: false }), head: { appendChild: (s: { src: string; async: boolean }) => appended.push(s) } }
      new Function('window', 'document', loaderSource('GTM-PD8CNKTR', '/'))(w, d)
      return { w, appended, listeners }
    }

    for (const pathname of ['/app', '/app/', '/app/w/1/inbox']) {
      const { w, appended, listeners } = run(pathname, 'complete')
      expect(w.dataLayer).toBeUndefined()
      expect(appended).toEqual([])
      expect(listeners).toEqual({})
    }

    const page = run('/privacy/')
    expect(page.w.dataLayer).toEqual([expect.objectContaining({ event: 'gtm.js', 'gtm.start': expect.any(Number) })])
    expect(page.appended).toEqual([])
    page.listeners.load()
    expect(page.appended).toEqual([{ src: 'https://www.googletagmanager.com/gtm.js?id=GTM-PD8CNKTR', async: true }])

    expect(run('/apps', 'complete').appended).toHaveLength(1)
  })

  it('skips external scripts when hashing', () => {
    expect(inlineScriptHashes('<script type="module" crossorigin src="/assets/index.js"></script>')).toEqual([])
  })
})
