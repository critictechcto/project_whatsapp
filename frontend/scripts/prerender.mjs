// Prerenders the landing page into dist/index.html after `vite build` and the SSR build of
// src/entry-server.tsx (see the `build` script in package.json).
//
// - dist/index.html: the landing page markup inside #root; main.tsx hydrates it.
// - dist/shell.html: the same document with an empty #root, for every other path (404.html, the
//   site pages and SPA fallbacks), so those never ship or flash the landing markup.
// - With VITE_APP_ONLY=true (the dashboard-only app.upchatz.com site) index.html is the empty shell
//   too: that host never serves the landing page.
// - Only the landing index.html gets the canonical link and og:url (SITE_URL): the shell also serves
//   the site pages and 404s, which must not claim to be the home page.
// - dist/<path>index.html for each of entry-server's `extraPages` (the WhatsApp API pricing
//   calculator, the setup checklist and the help centre pages): its markup, its own title, description,
//   canonical link, og tags, JSON-LD and robots noindex when `noindex` is set, and
//   <html data-prerendered> so the inline script shows it and main.tsx hydrates it.
// - All get the Content-Security-Policy meta tag (scripts/csp.mjs), hashed from their final text.
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { loadEnv } from 'vite'
import { injectCsp, verifyCsp } from './csp.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const dist = path.join(root, 'dist')
const ssrDir = path.join(root, 'node_modules', '.prerender')
const EMPTY_ROOT = '<div id="root"></div>'
const SITE_URL = 'https://upchatz.com/'

const template = await readFile(path.join(dist, 'index.html'), 'utf8')
if (template.split(EMPTY_ROOT).length !== 2) {
  throw new Error(`prerender: expected exactly one ${EMPTY_ROOT} in dist/index.html`)
}

// The same VITE_* values `vite build` saw: .env files for the production mode plus the environment.
const env = loadEnv('production', root, 'VITE_')
const appOnly = env.VITE_APP_ONLY === 'true'

let markup = ''
let extraPages = []
if (!appOnly) {
  const server = await import(pathToFileURL(path.join(ssrDir, 'entry-server.js')).href)
  const { render } = server
  markup = await render()
  extraPages = await Promise.all(
    server.extraPages.map(async (page) => ({ ...page, markup: await render(page.pathname) })),
  )
  for (const page of extraPages) {
    if (!page.markup.includes('id="main"')) throw new Error(`prerender: ${page.path} did not render its page`)
  }
  if (!markup.includes('id="main"')) {
    throw new Error('prerender: the rendered markup does not look like the landing page')
  }
}

function landingPage(html, markup) {
  const head = `    <link rel="canonical" href="${SITE_URL}" />
    <meta property="og:url" content="${SITE_URL}" />
  </head>`
  return html.replace('</head>', () => head).replace(EMPTY_ROOT, () => `<div id="root">${markup}</div>`)
}

const escapeAttr = (value) => value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')
const escapeText = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;')

/** Replaces one tag's attribute value; fails loudly if index.html no longer has the tag. */
function setContent(html, pattern, value, label) {
  if (!pattern.test(html)) throw new Error(`prerender: index.html has no ${label}`)
  return html.replace(pattern, (_, start, end) => `${start}${escapeAttr(value)}${end}`)
}

function extraPage(html, page) {
  const url = `${SITE_URL}${page.path}`
  // JSON-LD may not contain "</script": write "<" as its JSON escape (backslash u003c), so no string can close the tag.
  const ltEscape = String.fromCharCode(92) + 'u003c'
  const jsonLd = page
    .jsonLd(SITE_URL)
    .map((data) => `    <script type="application/ld+json">${JSON.stringify(data).replaceAll('<', ltEscape)}</script>`)
    .join(String.fromCharCode(10))
  let result = html.replace(/<html lang="([^"]*)">/, (_, lang) => `<html lang="${lang}" data-prerendered>`)
  if (!result.includes('data-prerendered')) throw new Error('prerender: index.html has no <html lang>')
  result = result.replace(/<title>[^<]*<\/title>/, () => `<title>${escapeText(page.title)}</title>`)
  result = setContent(result, /(<meta\s+name="description"\s+content=")[^"]*(")/, page.description, 'meta description')
  result = setContent(result, /(<meta\s+property="og:title"\s+content=")[^"]*(")/, page.title, 'og:title')
  result = setContent(result, /(<meta\s+property="og:description"\s+content=")[^"]*(")/, page.description, 'og:description')
  // Pages not ready for search engines (help guides still being written) say so in the written HTML.
  const robots = page.noindex ? `    <meta name="robots" content="noindex" />\n` : ''
  const head = `${robots}    <link rel="canonical" href="${url}" />
    <meta property="og:url" content="${url}" />
${jsonLd}
  </head>`
  return result.replace('</head>', () => head).replace(EMPTY_ROOT, () => `<div id="root">${page.markup}</div>`)
}

const pages = {
  'shell.html': injectCsp(template, env),
  'index.html': injectCsp(appOnly ? template : landingPage(template, markup), env),
}
for (const page of extraPages) {
  await mkdir(path.join(dist, page.path), { recursive: true })
  pages[path.join(page.path, 'index.html')] = injectCsp(extraPage(template, page), env)
}
for (const [file, html] of Object.entries(pages)) await writeFile(path.join(dist, file), html)
// Check what hosts will serve: every inline script on disk has its hash in the policy.
for (const file of Object.keys(pages)) verifyCsp(await readFile(path.join(dist, file), 'utf8'))
await rm(ssrDir, { recursive: true, force: true })

console.log(
  appOnly
    ? 'prerender: app-only build, empty shell -> dist/index.html and dist/shell.html (with CSP)'
    : `prerender: landing page ${(markup.length / 1024).toFixed(1)} kB -> dist/index.html; ${extraPages
        .map((page) => `${page.path}index.html`)
        .join(', ')}; empty shell -> dist/shell.html (with CSP)`,
)
