// Head tags and structured data of the help pages. scripts/prerender.mjs writes them into each page's
// <head> at build time (through entry-server.tsx's `extraPages`); useDocumentMeta sets the same title,
// description and canonical link in the browser. Structured data must match what visitors see.
import { HELP_SLUG, site } from '../../config/site'
import { groupMain, guideLabel, helpGuides, topicById, type HelpGuide } from './registry'
import { setupProblems } from './setupProblems'

/** Path of the help home or a guide on the site, without the deploy base: `help/` or `help/<slug>/`. */
export function helpPagePath(slug?: string) {
  return `${HELP_SLUG}/${slug ? `${slug}/` : ''}`
}

export const HELP_CENTRE_NAME = `${site.name} Help Centre`

export const helpHomeMeta = {
  title: `${HELP_CENTRE_NAME}: WhatsApp Business API setup guides`,
  description: `Step-by-step guides that take you from no Meta account to your first WhatsApp message with ${site.name}, in simple English.`,
}

export function guideMeta(guide: HelpGuide) {
  return { title: `${guide.metaTitle ?? guide.title} | ${site.name} Help`, description: guide.description }
}

function breadcrumb(items: { name: string; url?: string }[]) {
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: items.map((item, index) => ({
      '@type': 'ListItem',
      position: index + 1,
      name: item.name,
      ...(item.url ? { item: item.url } : {}),
    })),
  }
}

export function helpHomeJsonLd(siteUrl: string) {
  const url = `${siteUrl}${helpPagePath()}`
  return [
    {
      '@context': 'https://schema.org',
      '@type': 'CollectionPage',
      name: HELP_CENTRE_NAME,
      url,
      description: helpHomeMeta.description,
      inLanguage: 'en-IN',
      publisher: { '@type': 'Organization', name: site.name, url: siteUrl },
    },
    breadcrumb([
      { name: site.name, url: siteUrl },
      { name: 'Help Centre', url },
    ]),
  ]
}

/**
 * A guide's structured data: its breadcrumb (as shown above the title, with the main page of a split
 * guide for its other pages), and for a written guide a
 * TechArticle with the date its steps were last checked (drafts get none), and for the problems guide
 * its questions as FAQ data.
 */
export function guideJsonLd(guide: HelpGuide, siteUrl: string) {
  const url = `${siteUrl}${helpPagePath(guide.slug)}`
  const topic = topicById(guide.topic)
  const main = groupMain(guide)
  const crumbs = breadcrumb([
    { name: 'Help Centre', url: `${siteUrl}${helpPagePath()}` },
    { name: topic.title, url: `${siteUrl}${helpPagePath()}#${topic.id}` },
    ...(main !== guide ? [{ name: guideLabel(main), url: `${siteUrl}${helpPagePath(main.slug)}` }] : []),
    { name: guideLabel(guide) },
  ])
  if (guide.status !== 'published') return [crumbs]
  // The problems guide shows questions and answers: the same strings as FAQ data (setupProblems.ts).
  const faq =
    guide.slug === 'setup-problems'
      ? [
          {
            '@context': 'https://schema.org',
            '@type': 'FAQPage',
            mainEntity: setupProblems.map((item) => ({
              '@type': 'Question',
              name: item.question,
              acceptedAnswer: { '@type': 'Answer', text: item.answer },
            })),
          },
        ]
      : []
  return [
    {
      '@context': 'https://schema.org',
      '@type': 'TechArticle',
      headline: guide.title,
      description: guide.description,
      url,
      dateModified: guide.lastChecked,
      inLanguage: 'en-IN',
      author: { '@type': 'Organization', name: site.name, url: siteUrl },
      publisher: { '@type': 'Organization', name: site.name, url: siteUrl },
    },
    crumbs,
    ...faq,
  ]
}

export type HelpPrerenderPage = {
  /** Path under the site root, e.g. `help/create-upchatz-account/`. */
  path: string
  /** The path as the browser sees it, under the deploy base. */
  pathname: string
  title: string
  description: string
  /** Guides still being written: `<meta name="robots" content="noindex">` in the written page. */
  noindex: boolean
  jsonLd: (siteUrl: string) => object[]
}

/** The help home and every guide in the registry, for entry-server.tsx's `extraPages`. */
export function helpPrerenderPages(base: string = import.meta.env.BASE_URL): HelpPrerenderPage[] {
  return [
    {
      path: helpPagePath(),
      pathname: `${base}${helpPagePath()}`,
      ...helpHomeMeta,
      noindex: false,
      jsonLd: helpHomeJsonLd,
    },
    ...helpGuides.map((guide) => ({
      path: helpPagePath(guide.slug),
      pathname: `${base}${helpPagePath(guide.slug)}`,
      ...guideMeta(guide),
      noindex: guide.status !== 'published',
      jsonLd: (siteUrl: string) => guideJsonLd(guide, siteUrl),
    })),
  ]
}
