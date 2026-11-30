import type { LucideIcon } from 'lucide-react'
import type { HttpHandler } from 'msw'
import type { RouteObject } from 'react-router'
import type { Role } from '../../../lib/roles'

/** Route metadata read by the shell (document title, role gate). */
export type AreaRouteHandle = {
  /** Page title, shown in the document title. */
  title?: string
  /** Members below this role see a "no access" state instead of the page. */
  minRole?: Role
}

/**
 * A route inside `/app/w/:workspaceId/`. Paths are relative (`'templates'`, `'templates/:id'`).
 * Always use `lazy` so each area stays in its own chunk.
 */
export type AreaRoute = RouteObject & { handle?: AreaRouteHandle }

/** Collapsible sidebar sections, by use case. Items without one sit at the top level. */
export type NavSection = 'commerce' | 'marketing' | 'workspace'

/** @deprecated Use `section`. `'manage'` places an item in the Workspace section; `'main'` is top level. */
export type NavGroup = 'main' | 'manage'

export type NavItem = {
  id: string
  label: string
  /** Relative to `/app/w/:workspaceId/`; `''` is the workspace home. */
  to: string
  icon: LucideIcon
  /** Sort order, ascending: among top-level entries, or within the item's section. */
  order: number
  /** The collapsible section the item sits in; top level when absent. */
  section?: NavSection
  /** @deprecated Use `section` (`'manage'` is read as `section: 'workspace'`). */
  group?: NavGroup
  /** Hidden for members below this role. Default `viewer`. */
  minRole?: Role
  /** Only active on an exact match (used by home). */
  end?: boolean
}

export type AreaMockHandlers = HttpHandler[]
