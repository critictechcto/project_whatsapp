// Google Tag Manager on the public website (upchatz.com: landing page, pricing calculator, setup
// checklist, privacy, terms, contact and 404). Off unless VITE_GTM_ID is set, and never in
// app-only builds (VITE_APP_ONLY=true, the app.upchatz.com dashboard).
//
// - vite.config.ts emits gtm-loader.js (loaderSource below) and adds
//   <script async src="<base>gtm-loader.js"> to the head of index.html, so every page built from it
//   (dist/index.html, the prerendered pages and dist/shell.html with its copies) gets it.
// - The loader is a same-origin file, not an inline script, so the CSP needs no new hash. It skips
//   /app paths (upchatz.com only redirects those to the dashboard host), pushes gtm.start at once
//   and fetches gtm.js after the window load event, so it never competes with the first render.
// - scripts/csp.mjs adds GTM_HOSTS whenever gtmId(env) is set. 'unsafe-eval' stays out, so GTM
//   Custom HTML and Custom JavaScript variables don't run; Google's own tag templates (GA4) do.

/** The container id for this build, or '' when GTM is off. Throws on a malformed id. */
export function gtmId(env) {
  const id = (env.VITE_GTM_ID ?? '').trim()
  if (!id || env.VITE_APP_ONLY === 'true') return ''
  if (!/^GTM-[A-Z0-9]{4,12}$/.test(id)) throw new Error(`gtm: VITE_GTM_ID must look like GTM-XXXXXXX, got ${JSON.stringify(id)}`)
  return id
}

/**
 * Hosts GTM and GA4 need, per Google's CSP guide for Tag Manager and GA4
 * (developers.google.com/tag-platform/security/guides/csp). GA4 also sends each hit to
 * www.google.com/g/collect (seen with container GTM-PD8CNKTR, 2026-12). Google Signals' regional
 * google.<tld> and *.g.doubleclick.net hosts and Ads tags are not allowed: add their hosts here before
 * turning them on in GTM.
 */
export const GTM_HOSTS = {
  script: ['https://www.googletagmanager.com'],
  connect: [
    'https://www.googletagmanager.com',
    'https://*.google-analytics.com',
    'https://*.analytics.google.com',
    'https://www.google.com',
  ],
  img: ['https://www.googletagmanager.com', 'https://*.google-analytics.com', 'https://www.google.com'],
}

export const LOADER_FILE = 'gtm-loader.js'

/** The loader script. `id` must come from gtmId() and `base` is the build's absolute base path. */
export function loaderSource(id, base) {
  return `// Google Tag Manager for the public site (scripts/gtm.mjs). Not loaded on /app paths.
;(function (id, base, w, d) {
  var path = w.location.pathname
  if (path === base + 'app' || path.indexOf(base + 'app/') === 0) return
  w.dataLayer = w.dataLayer || []
  w.dataLayer.push({ 'gtm.start': new Date().getTime(), event: 'gtm.js' })
  function load() {
    var s = d.createElement('script')
    s.async = true
    s.src = 'https://www.googletagmanager.com/gtm.js?id=' + encodeURIComponent(id)
    d.head.appendChild(s)
  }
  if (d.readyState === 'complete') load()
  else w.addEventListener('load', load, { once: true })
})(${JSON.stringify(id)}, ${JSON.stringify(base)}, window, document)
`
}
