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

  it('loads the help centre with a dynamic import, and each guide on its own', () => {
    const app = readFileSync(path.join(src, 'App.tsx'), 'utf8')
    expect(app).toContain("lazy(() => import('./features/help/HelpApp'))")
    const articles = readFileSync(path.join(src, 'features/help/articles.ts'), 'utf8')
    expect(articles).toMatch(/import\.meta\.glob<[^>]*>\('\.\/articles\/\*\.tsx'\)/)
    expect(articles).not.toMatch(/eager/)
  })
})
