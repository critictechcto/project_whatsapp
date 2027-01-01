/**
 * The one file that wires feature areas into the shell. Feature agents never edit it:
 * they edit `<area>/routes.tsx`, `<area>/nav.ts` and `<area>/mocks.ts` (mocks are wired in `./mocks.ts`).
 */
import { Building2, Megaphone, ShoppingCart, type LucideIcon } from 'lucide-react'
import { hasRole, type Role } from '../../../lib/roles'
import { nav as analyticsNav } from '../analytics/nav'
import { routes as analyticsRoutes } from '../analytics/routes'
import { nav as automationsNav } from '../automations/nav'
import { routes as automationsRoutes } from '../automations/routes'
import { nav as billingNav } from '../billing/nav'
import { routes as billingRoutes } from '../billing/routes'
import { nav as campaignsNav } from '../campaigns/nav'
import { routes as campaignsRoutes } from '../campaigns/routes'
import { nav as catalogNav } from '../catalog/nav'
import { routes as catalogRoutes } from '../catalog/routes'
import { nav as contactsNav } from '../contacts/nav'
import { routes as contactsRoutes } from '../contacts/routes'
import { nav as developerNav } from '../developer/nav'
import { routes as developerRoutes } from '../developer/routes'
import { nav as homeNav } from '../home/nav'
import { routes as homeRoutes } from '../home/routes'
import { nav as inboxNav } from '../inbox/nav'
import { routes as inboxRoutes } from '../inbox/routes'
import { nav as offersNav } from '../offers/nav'
import { routes as offersRoutes } from '../offers/routes'
import { nav as ordersNav } from '../orders/nav'
import { routes as ordersRoutes } from '../orders/routes'
import { nav as settingsNav } from '../settings/nav'
import { routes as settingsRoutes } from '../settings/routes'
import { nav as storeNav } from '../store/nav'
import { routes as storeRoutes } from '../store/routes'
import { nav as teamNav } from '../team/nav'
import { routes as teamRoutes } from '../team/routes'
import { nav as templatesNav } from '../templates/nav'
import { routes as templatesRoutes } from '../templates/routes'
import { nav as whatsappNav } from '../whatsapp/nav'
import { routes as whatsappRoutes } from '../whatsapp/routes'
import type { AreaRoute, NavItem, NavSection } from './types'

export const areaRoutes: AreaRoute[] = [
  ...homeRoutes,
  ...inboxRoutes,
  ...contactsRoutes,
  ...campaignsRoutes,
  ...templatesRoutes,
  ...automationsRoutes,
  ...catalogRoutes,
  ...ordersRoutes,
  ...storeRoutes,
  ...offersRoutes,
  ...analyticsRoutes,
  ...whatsappRoutes,
  ...teamRoutes,
  ...developerRoutes,
  ...billingRoutes,
  ...settingsRoutes,
]

export const navItems: NavItem[] = [
  ...homeNav,
  ...inboxNav,
  ...contactsNav,
  ...campaignsNav,
  ...templatesNav,
  ...automationsNav,
  ...catalogNav,
  ...ordersNav,
  ...storeNav,
  ...offersNav,
  ...analyticsNav,
  ...whatsappNav,
  ...teamNav,
  ...developerNav,
  ...billingNav,
  ...settingsNav,
].sort((a, b) => a.order - b.order)

export type NavSectionDef = {
  id: NavSection
  label: string
  icon: LucideIcon
  /** Position among the top-level items (Home 10, Inbox 20, Contacts 30, Analytics 100). */
  order: number
}

/** The collapsible sidebar sections, by use case. */
export const navSections: NavSectionDef[] = [
  { id: 'commerce', label: 'E-commerce', icon: ShoppingCart, order: 35 },
  { id: 'marketing', label: 'Marketing', icon: Megaphone, order: 38 },
  { id: 'workspace', label: 'Workspace', icon: Building2, order: 1000 },
]

/** The section an item sits in, or undefined for a top-level item. */
export function sectionOf(item: Pick<NavItem, 'section' | 'group'>): NavSection | undefined {
  return item.section ?? (item.group === 'manage' ? 'workspace' : undefined)
}

/** Nav items a role can see, flat and in order. */
export function visibleNavItems(role: Role | undefined): NavItem[] {
  return navItems.filter((item) => hasRole(role, item.minRole ?? 'viewer'))
}

export type NavEntry =
  | { kind: 'item'; item: NavItem }
  | { kind: 'section'; section: NavSectionDef; items: NavItem[] }

/** The sidebar for a role: top-level items and sections in order; a section with no visible item is left out. */
export function visibleNavTree(role: Role | undefined): NavEntry[] {
  const items = visibleNavItems(role)
  const entries: NavEntry[] = [
    ...items.filter((item) => !sectionOf(item)).map((item): NavEntry => ({ kind: 'item', item })),
    ...navSections
      .map((section): NavEntry => ({ kind: 'section', section, items: items.filter((item) => sectionOf(item) === section.id) }))
      .filter((entry) => entry.kind === 'item' || entry.items.length > 0),
  ]
  const orderOf = (entry: NavEntry) => (entry.kind === 'item' ? entry.item.order : entry.section.order)
  return entries.sort((a, b) => orderOf(a) - orderOf(b))
}
