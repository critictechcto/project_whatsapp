// Instant search over the registry, in the browser: guide titles, headings, keywords and descriptions.
// No index to build or download, no outside service. Beginners type words like "OTP", "card" or
// "forgot password", so keywords weigh almost as much as titles.
import { helpHref } from '../../config/site'
import { guideLabel, helpGuides, topicById, type HelpGuide } from './registry'

export type SearchResult = {
  guide: HelpGuide
  /** The heading the query matched best, when it is a better target than the top of the page. */
  heading: { id: string; title: string } | null
  href: string
  /** Shown under the result: the topic, and the heading when there is one. */
  context: string
  score: number
}

/** Words that say nothing about what someone is looking for. */
const STOP_WORDS = new Set([
  'a', 'an', 'and', 'are', 'can', 'do', 'does', 'for', 'get', 'how', 'i', 'in', 'is', 'it', 'me', 'my', 'of', 'on',
  'or', 'the', 'to', 'what', 'when', 'where', 'why', 'with', 'you', 'your',
])

/** Lower-cased words, with apostrophes and punctuation removed: "Doesn’t work?" → ["doesnt", "work"]. */
export function words(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[’'`]/g, '')
    .split(/[^a-z0-9₹]+/)
    .filter(Boolean)
}

function queryTerms(query: string): string[] {
  const all = words(query)
  const meaningful = all.filter((word) => !STOP_WORDS.has(word))
  return meaningful.length > 0 ? meaningful : all
}

type Field = { weight: number; words: string[]; heading?: { id: string; title: string } }

function fieldsOf(guide: HelpGuide): Field[] {
  return [
    { weight: 10, words: words(`${guide.title} ${guide.menuTitle ?? ''}`) },
    { weight: 8, words: guide.keywords.flatMap(words) },
    ...guide.headings.map((heading) => ({ weight: 6, words: words(heading.title), heading })),
    { weight: 3, words: words(guide.description) },
    { weight: 2, words: words(topicById(guide.topic).title) },
  ]
}

/** How well one query word matches one field word: whole word, start of a word, or inside a long word. */
function wordMatch(term: string, word: string): number {
  if (word === term) return 1
  if (word.startsWith(term)) return term.length >= 2 ? 0.8 : 0
  if (term.length >= 4 && word.includes(term)) return 0.5
  // "verification" for "verify", "confirmed" for "confirm": a shared stem of five letters or more.
  if (term.length >= 5 && word.length >= 5 && word.slice(0, 5) === term.slice(0, 5)) return 0.4
  return 0
}

const index = helpGuides.map((guide) => ({ guide, fields: fieldsOf(guide) }))

/**
 * Guides matching `query`, best first. Every meaningful word of the query must match somewhere in a
 * guide; when no guide matches them all, guides matching any word are returned instead.
 */
export function searchHelp(query: string, limit = 8): SearchResult[] {
  const terms = queryTerms(query)
  if (terms.length === 0) return []

  const scored = index.map(({ guide, fields }) => {
    let score = 0
    let matched = 0
    const headingScores = new Map<string, { heading: { id: string; title: string }; score: number }>()
    for (const term of terms) {
      let best = 0
      for (const field of fields) {
        const match = Math.max(0, ...field.words.map((word) => wordMatch(term, word)))
        if (match === 0) continue
        best = Math.max(best, match * field.weight)
        if (field.heading) {
          const entry = headingScores.get(field.heading.id) ?? { heading: field.heading, score: 0 }
          entry.score += match
          headingScores.set(field.heading.id, entry)
        }
      }
      if (best > 0) matched += 1
      score += best
    }
    // A heading is the target only when it matches at least as much of the query as the guide's title.
    const titleWords = fields[0].words
    const titleMatches = terms.filter((term) => titleWords.some((word) => wordMatch(term, word) > 0)).length
    const bestHeading = [...headingScores.values()].sort((a, b) => b.score - a.score)[0]
    const heading = bestHeading && bestHeading.score >= Math.max(1, titleMatches) * 0.8 ? bestHeading.heading : null
    // Written guides first among equals: they answer the question today.
    if (guide.status === 'published') score += 0.5
    return { guide, score, matched, heading }
  })

  const all = scored.filter((item) => item.matched === terms.length)
  const results = (all.length > 0 ? all : scored.filter((item) => item.matched > 0)).sort(
    (a, b) => b.score - a.score || helpGuides.indexOf(a.guide) - helpGuides.indexOf(b.guide),
  )

  return results.slice(0, limit).map(({ guide, score, heading }) => {
    const topic = topicById(guide.topic).title
    return {
      guide,
      heading,
      href: helpHref(guide.slug, heading?.id),
      context: heading ? `${topic}, ${heading.title}` : topic,
      score,
    }
  })
}

/** The label of a result: the guide's menu label. */
export function resultLabel(result: SearchResult) {
  return guideLabel(result.guide)
}
