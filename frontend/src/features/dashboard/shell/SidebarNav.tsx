import { useEffect, useId, useLayoutEffect } from 'react'
import { ChevronRight } from 'lucide-react'
import { matchPath, NavLink, useLocation } from 'react-router'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { visibleNavTree, type NavSectionDef } from '../registry'
import { prefetchArea, prefetchAreasWhenIdle } from '../registry/prefetch'
import type { NavItem } from '../registry/types'
import { setNavSectionOpen, useNavSections } from './navSections'

/** Row sizing shared by links and section buttons: 36 px (32 px nested), 44 px on touch screens. */
const rowClass =
  'relative flex w-full items-center gap-2.5 overflow-hidden rounded-md px-2.5 text-sm transition-colors pointer-coarse:h-11'

function hrefFor(workspaceId: string, item: Pick<NavItem, 'to'>) {
  return item.to ? `/app/w/${workspaceId}/${item.to}` : `/app/w/${workspaceId}`
}

function isActive(item: NavItem, workspaceId: string, pathname: string) {
  return matchPath({ path: hrefFor(workspaceId, item), end: Boolean(item.end) }, pathname) !== null
}

function NavItemLink({ item, nested, onNavigate }: { item: NavItem; nested?: boolean; onNavigate?: () => void }) {
  const { workspaceId } = useWorkspace()
  const Icon = item.icon
  return (
    <NavLink
      to={hrefFor(workspaceId, item)}
      end={item.end}
      data-tour={item.id}
      onClick={onNavigate}
      onPointerEnter={() => prefetchArea(item.to)}
      onFocus={() => prefetchArea(item.to)}
      onTouchStart={() => prefetchArea(item.to)}
      className={({ isActive: active, isPending }) =>
        cn(
          rowClass,
          nested ? 'h-8' : 'h-9',
          active || isPending ? 'bg-ink/[0.06] font-medium text-ink' : 'text-ink-2 hover:bg-ink/[0.04] hover:text-ink',
        )
      }
    >
      {({ isPending }) => (
        <>
          {/* Nested rows sit on the section's guide line, without an icon. */}
          {!nested && <Icon className={cn('size-4 shrink-0', isPending ? 'text-accent' : 'text-muted')} aria-hidden="true" />}
          <span className="min-w-0 truncate">{item.label}</span>
          {isPending && (
            <span aria-hidden="true" className="absolute inset-x-2.5 bottom-0 h-0.5 overflow-hidden rounded-full">
              <span className="route-progress-bar block h-full w-2/5 rounded-full bg-accent" />
            </span>
          )}
        </>
      )}
    </NavLink>
  )
}

function NavSectionGroup({
  section,
  items,
  open,
  containsActive,
  onNavigate,
}: {
  section: NavSectionDef
  items: NavItem[]
  open: boolean
  containsActive: boolean
  onNavigate?: () => void
}) {
  const listId = useId()
  const Icon = section.icon
  // A collapsed section holding the current page is marked, so the page is never "nowhere" in the nav.
  const marked = containsActive && !open

  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        data-nav-section={section.id}
        onClick={() => setNavSectionOpen(section.id, !open)}
        onPointerEnter={() => items.forEach((item) => prefetchArea(item.to))}
        className={cn(
          rowClass,
          'h-9 text-left',
          marked ? 'bg-ink/[0.06] font-medium text-ink' : 'text-ink-2 hover:bg-ink/[0.04] hover:text-ink',
        )}
      >
        <Icon className="size-4 shrink-0 text-muted" aria-hidden="true" />
        <span className="min-w-0 flex-1 truncate">{section.label}</span>
        <ChevronRight
          className={cn('size-4 shrink-0 text-muted motion-safe:transition-transform', open && 'rotate-90')}
          aria-hidden="true"
        />
      </button>
      {/* Kept in the DOM while collapsed (hidden), so aria-controls resolves and the tour can find its items. */}
      <ul id={listId} hidden={!open} className="ml-[1.1875rem] mt-0.5 flex flex-col gap-0.5 border-l border-line-2 pl-1.5">
        {items.map((item) => (
          <li key={item.id}>
            <NavItemLink item={item} nested onNavigate={onNavigate} />
          </li>
        ))}
      </ul>
    </li>
  )
}

/**
 * The workspace navigation: Home, Inbox and Contacts, then sections by use case (E-commerce,
 * Marketing) that expand to their pages, Analytics, and the Workspace section. A section opens by
 * itself when the current page is inside it, and stays as the person last left it.
 */
export function SidebarNav({ onNavigate }: { onNavigate?: () => void }) {
  const { workspaceId, role } = useWorkspace()
  const { pathname } = useLocation()
  const entries = visibleNavTree(role)
  const sections = useNavSections()
  const itemsKey = entries
    .flatMap((entry) => (entry.kind === 'item' ? [entry.item] : entry.items))
    .map((item) => item.to)
    .join('|')

  // Fetch every area's code in the background once the current page has settled, so later clicks
  // open instantly; hovering or focusing a link fetches that one right away.
  useEffect(() => prefetchAreasWhenIdle(itemsKey.split('|').map((to) => ({ to }))), [itemsKey])

  let activeSection: NavSectionDef['id'] | undefined
  for (const entry of entries) {
    if (entry.kind === 'section' && entry.items.some((item) => isActive(item, workspaceId, pathname))) {
      activeSection = entry.section.id
    }
  }

  // Arriving on a page inside a section (from any link) opens that section before paint. Moving
  // between pages of the same section leaves it as the person set it.
  useLayoutEffect(() => {
    if (activeSection) setNavSectionOpen(activeSection, true)
  }, [activeSection])

  return (
    <nav aria-label="Workspace">
      <ul className="flex flex-col gap-0.5">
        {entries.map((entry) =>
          entry.kind === 'item' ? (
            <li key={entry.item.id}>
              <NavItemLink item={entry.item} onNavigate={onNavigate} />
            </li>
          ) : (
            <NavSectionGroup
              key={entry.section.id}
              section={entry.section}
              items={entry.items}
              open={
                (sections.expanded[entry.section.id] ?? entry.section.id === activeSection) ||
                sections.revealed === entry.section.id
              }
              containsActive={entry.section.id === activeSection}
              onNavigate={onNavigate}
            />
          ),
        )}
      </ul>
    </nav>
  )
}
