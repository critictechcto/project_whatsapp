import { lazy, type ComponentType, type LazyExoticComponent } from 'react'

/**
 * One lazily loaded module per written guide (`articles/<slug>.tsx`, default export): opening a guide
 * downloads only its own text. Vite turns each file into its own chunk; `lazy` loads nothing until the
 * guide renders.
 */
const loaders = import.meta.glob<{ default: ComponentType }>('./articles/*.tsx')

const slugOf = (file: string) => file.replace(/^\.\/articles\//, '').replace(/\.tsx$/, '')

/** Each written guide's content, by slug. */
export const articles: Partial<Record<string, LazyExoticComponent<ComponentType>>> = Object.fromEntries(
  Object.entries(loaders).map(([file, load]) => [slugOf(file), lazy(load)]),
)

/** Slugs that have a content file. */
export const articleSlugs: string[] = Object.keys(articles)
