import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

/*
 * The landing page's bundle must not grow with help content: the help centre is reached only through
 * App.tsx's dynamic import, and each guide only through articles.ts. This walks the static imports from
 * main.tsx (what the browser loads for the landing page) and checks none of them is a help module.
 */
const src = path.resolve(__dirname, '../..')

const STATIC_IMPORT = /^\s*(?:import|export)\s+(?!type\b)(?:[^'"]*?\sfrom\s+)?['"]([^'"]+)['"]/gm

function resolve(from: string, specifier: string): string | null {
  if (!specifier.startsWith('.')) return null
  const target = path.resolve(path.dirname(from), specifier)
  for (const candidate of [target, `${target}.ts`, `${target}.tsx`, path.join(target, 'index.ts'), path.join(target, 'index.tsx')]) {
    if (/\.(ts|tsx)$/.test(candidate) && existsSync(candidate)) return candidate
  }
  return null
}

function staticGraph(entry: string): Set<string> {
  const seen = new Set<string>()
  const queue = [entry]
  while (queue.length > 0) {
    const file = queue.pop()!
    if (seen.has(file)) continue
    seen.add(file)
    // Type-only imports vanish at build time; `import type` lines are skipped by the pattern.
    const code = readFileSync(file, 'utf8')
    for (const match of code.matchAll(STATIC_IMPORT)) {
      const next = resolve(file, match[1])
      if (next) queue.push(next)
    }
  }
  return seen
}

describe('help centre bundle', () => {
  const graph = [...staticGraph(path.join(src, 'main.tsx'))].map((file) => path.relative(src, file).replaceAll('\\', '/'))

  it('walks the landing entry (sanity check)', () => {
    expect(graph).toContain('App.tsx')
    expect(graph).toContain('features/landing/LandingPage.tsx')
    expect(graph).toContain('config/site.ts')
  })

  it('keeps every help module out of the landing bundle', () => {
    expect(graph.filter((file) => file.startsWith('features/help/'))).toEqual([])
  })

  it('keeps the failure code list out of the landing bundle, and the long help text out of the dashboard', () => {
    // The short list is shared by the dashboard and the help guide; it imports nothing itself.
    expect(graph).not.toContain('components/app/whatsapp/failureCodes.ts')
    const list = readFileSync(path.join(src, 'components/app/whatsapp/failureCodes.ts'), 'utf8')
    expect(list.match(STATIC_IMPORT) ?? []).toEqual([])
    // The guide's long text (failedMessages.ts) and its code cards load only with its pages' articles,
    // not with the help centre; the old-anchor list is for tests only.
    const helpApp = [...staticGraph(path.join(src, 'features/help/HelpApp.tsx'))].map((file) => path.relative(src, file).replaceAll('\\', '/'))
    expect(helpApp).toContain('components/app/whatsapp/failureCodes.ts')
    for (const file of ['features/help/failedMessages.ts', 'features/help/components/FailureCodeCards.tsx', 'features/help/legacyHelpAnchors.ts']) {
      expect(helpApp, file).not.toContain(file)
    }
    // No dashboard file imports a help centre module, so no help text reaches the dashboard; the links
    // to the split guides' pages use the short lists only.
    for (const file of [
      'components/app/whatsapp/deliveryError.ts',
      'features/dashboard/campaigns/recipientText.ts',
      'features/dashboard/analytics/format.ts',
      'features/dashboard/help/FailureHelpLink.tsx',
      'features/dashboard/alerts/copy.ts',
      'features/dashboard/developer/DeveloperActivityPage.tsx',
      'features/dashboard/developer/DeveloperKeysPage.tsx',
    ]) {
      const reached = [...staticGraph(path.join(src, file))].map((item) => path.relative(src, item).replaceAll('\\', '/'))
      expect(reached.filter((item) => item.startsWith('features/help/')), file).toEqual([])
    }
  })

  it('keeps the API error code list short, import-free and out of the landing bundle', () => {
    // The dashboard's API activity list links refused requests with it; the explanations stay in the guide.
    expect(graph).not.toContain('config/developerApiErrors.ts')
    const list = readFileSync(path.join(src, 'config/developerApiErrors.ts'), 'utf8')
    expect(list.match(STATIC_IMPORT) ?? []).toEqual([])
  })

  it('loads the help centre with a dynamic import, and each guide on its own', () => {
    const app = readFileSync(path.join(src, 'App.tsx'), 'utf8')
    expect(app).toContain("lazy(() => import('./features/help/HelpApp'))")
    const articles = readFileSync(path.join(src, 'features/help/articles.ts'), 'utf8')
    expect(articles).toMatch(/import\.meta\.glob<[^>]*>\('\.\/articles\/\*\.tsx'\)/)
    expect(articles).not.toMatch(/eager/)
  })
})
