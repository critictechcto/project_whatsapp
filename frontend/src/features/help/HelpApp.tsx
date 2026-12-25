import { NotFoundPage } from '../site-pages/NotFoundPage'
import { GuidePage } from './GuidePage'
import { HelpHomePage } from './HelpHomePage'
import { helpRouteFor } from './registry'

/**
 * Entry of the lazy help centre chunk (App.tsx): the help home, a guide, or the noindex not-found page
 * for help addresses the registry doesn't know. Every help page is a full page load, prerendered at
 * build time (entry-server.tsx) and hydrated by main.tsx.
 */
export default function HelpApp({ pathname }: { pathname: string }) {
  const route = helpRouteFor(pathname)
  switch (route.kind) {
    case 'home':
      return <HelpHomePage />
    case 'guide':
      return <GuidePage key={route.guide.slug} guide={route.guide} />
    case 'not-found':
      return <NotFoundPage />
  }
}
