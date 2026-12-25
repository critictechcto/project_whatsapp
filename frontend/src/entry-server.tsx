import { StrictMode } from 'react'
import { prerender } from 'react-dom/static'
import App from './App'
import {
  pricingCalculatorJsonLd,
  pricingCalculatorMeta,
  pricingCalculatorPath,
} from './features/pricing-calculator/content'
import { helpPrerenderPages } from './features/help/seo'
import { setupChecklistJsonLd, setupChecklistMeta, setupChecklistPath } from './features/setup-checklist/content'

/*
 * Build-time prerender of the landing page, the pricing calculator and the setup checklist page (scripts/prerender.mjs).
 * Renders the same tree that main.tsx hydrates, so anything read during render must not depend on the
 * browser: reduced motion, pointer type and viewport size switch in effects or through
 * `usePrefersReducedMotion`.
 */
export async function render(path: string = import.meta.env.BASE_URL): Promise<string> {
  const { prelude } = await prerender(
    <StrictMode>
      <App path={path} />
    </StrictMode>,
    // Write every Suspense boundary in place. React otherwise moves large ones that finished late (a
    // help guide's lazily loaded text) to the end of the page with an inline script that swaps them in:
    // static pages must work without it, and hydrate straight from the markup.
    { progressiveChunkSize: Number.POSITIVE_INFINITY },
  )
  return new Response(prelude).text()
}

/** Pages besides the landing page that get their own prerendered `<path>index.html` and head tags. */
export const extraPages = [
  {
    path: pricingCalculatorPath,
    /** The path as the browser sees it, under the deploy base. */
    pathname: `${import.meta.env.BASE_URL}${pricingCalculatorPath}`,
    title: pricingCalculatorMeta.title,
    description: pricingCalculatorMeta.description,
    jsonLd: pricingCalculatorJsonLd,
  },
  {
    path: setupChecklistPath,
    pathname: `${import.meta.env.BASE_URL}${setupChecklistPath}`,
    title: setupChecklistMeta.title,
    description: setupChecklistMeta.description,
    jsonLd: setupChecklistJsonLd,
  },
  // The help centre: its home and every guide in features/help/registry.ts. Guides still being written
  // are prerendered too (so they answer 200) with `noindex`.
  ...helpPrerenderPages(),
]
