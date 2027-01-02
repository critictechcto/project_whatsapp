import { memo, useEffect, useId, useLayoutEffect, useMemo } from 'react'
import { ChevronRight, CircleHelp, ExternalLink } from 'lucide-react'
import { matchPath, NavLink, useLocation } from 'react-router'
import { helpUrl } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { visibleNavTree, type NavSectionDef } from '../registry'
import { prefetchArea, prefetchAreasWhenIdle } from '../registry/prefetch'
import type { NavItem } from '../registry/types'
import { useNavMarks } from '../alerts/alertsContext'
import { combineMarks, type NavMark } from '../alerts/marks'
import { NavMarkDescription, NavMarkIcon } from '../alerts/ShellAlertControls'
import { setNavSectionOpen, useNavSections } from './navSections'

/** Row sizing shared by links and section buttons: 36 px (32 px nested), 44 px on touch screens. */
const rowClass =
  'group/row relative flex w-full items-center gap-2.5 overflow-hidden rounded-md px-2.5 text-sm transition-colors duration-150 pointer-coarse:h-11'

/**
 * The accent bar on the current row. It grows from the middle (transform only, so it never causes
 * layout) and shrinks away when the row stops being current.
 */
function ActiveBar({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-accent motion-safe:transition-transform motion-safe:duration-200 motion-safe:ease-out',
        on ? 'scale-y-100' : 'scale-y-0',
      )}
    />
  )
}

function hrefFor(workspaceId: string, item: Pick<NavItem, 'to'>) {
  return item.to ? `/app/w/${workspaceId}/${item.to}` : `/app/w/${workspaceId}`
}

function isActive(item: NavItem, workspaceId: string, pathname: string) {
  return matchPath({ path: hrefFor(workspaceId, item), end: Boolean(item.end) }, pathname) !== null
}

const NavItemLink = memo(function NavItemLink({
  item,
  nested,
  mark,
  onNavigate,
}: {
  item: NavItem
  nested?: boolean
  /** The item's alert mark (alerts/marks.ts), if any. */
  mark?: NavMark
  onNavigate?: () => void
}) {
  const { workspaceId } = useWorkspace()
  const markId = useId()
  const Icon = item.icon
  return (
    <>
      <NavLink
        to={hrefFor(workspaceId, item)}
        end={item.end}
        data-tour={item.id}
        aria-describedby={mark ? markId : undefined}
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
        {({ isActive: active, isPending }) => (
          <>
            <ActiveBar on={active} />
            {/* Nested rows sit on the section's guide line, without an icon. */}
            {!nested && (
              <Icon
                className={cn(
                  'size-4 shrink-0 transition-colors duration-150',
                  isPending ? 'text-accent' : active ? 'text-ink' : 'text-muted group-hover/row:text-ink-2',
                )}
                aria-hidden="true"
              />
            )}
            <span className="min-w-0 flex-1 truncate motion-safe:transition-transform motion-safe:duration-150 motion-safe:group-hover/row:translate-x-0.5">
              {item.label}
            </span>
            {mark && <NavMarkIcon mark={mark} />}
            {isPending && (
              <span aria-hidden="true" className="absolute inset-x-2.5 bottom-0 h-0.5 overflow-hidden rounded-full">
                <span className="route-progress-bar block h-full w-2/5 rounded-full bg-accent" />
              </span>
            )}
          </>
        )}
      </NavLink>
      {mark && <NavMarkDescription id={markId} mark={mark} />}
    </>
  )
})

/**
 * The help centre, for every role. It links out to the public site in a new tab and is not an area:
 * no route, no prefetch, no tour anchor and no alert mark.
 */
function HelpCentreLink({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <a
      href={helpUrl()}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onNavigate}
      className={cn(rowClass, 'h-9 text-ink-2 hover:bg-ink/[0.04] hover:text-ink')}
    >
      <CircleHelp
        className="size-4 shrink-0 text-muted transition-colors duration-150 group-hover/row:text-ink-2"
        aria-hidden="true"
      />
      <span className="min-w-0 flex-1 truncate motion-safe:transition-transform motion-safe:duration-150 motion-safe:group-hover/row:translate-x-0.5">
        Help
      </span>
      <ExternalLink className="size-3.5 shrink-0 text-muted" aria-hidden="true" />
      {/* The space stays outside the hidden span: accessible-name rules trim each element's own text. */}
      {' '}
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  )
}

const NavSectionGroup = memo(function NavSectionGroup({
  section,
  items,
  marks,
  open,
  containsActive,
  onNavigate,
}: {
  section: NavSectionDef
  items: NavItem[]
  /** Alert marks of the nav items, by item id. */
  marks: ReadonlyMap<string, NavMark>
  open: boolean
  containsActive: boolean
  onNavigate?: () => void
}) {
  const listId = useId()
  const markId = useId()
  // Collapsed, the section carries its pages' marks, so a problem is never hidden in a closed section.
  const sectionMark = open ? undefined : combineMarks(items.map((item) => marks.get(item.id)))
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
        aria-describedby={sectionMark ? markId : undefined}
        onClick={() => setNavSectionOpen(section.id, !open)}
        onPointerEnter={() => items.forEach((item) => prefetchArea(item.to))}
        className={cn(
          rowClass,
          'h-9 text-left',
          marked ? 'bg-ink/[0.06] font-medium text-ink' : 'text-ink-2 hover:bg-ink/[0.04] hover:text-ink',
        )}
      >
        <ActiveBar on={marked} />
        <Icon
          className={cn(
            'size-4 shrink-0 transition-colors duration-150',
            marked ? 'text-ink' : 'text-muted group-hover/row:text-ink-2',
          )}
          aria-hidden="true"
        />
        <span className="min-w-0 flex-1 truncate">{section.label}</span>
        {sectionMark && <NavMarkIcon mark={sectionMark} />}
        <ChevronRight
          className={cn(
            'size-4 shrink-0 text-muted motion-safe:transition-transform motion-safe:duration-200 motion-safe:ease-out',
            open && 'rotate-90',
          )}
          aria-hidden="true"
        />
      </button>
      {sectionMark && <NavMarkDescription id={markId} mark={sectionMark} />}
      {/*
        Kept in the DOM while collapsed, so aria-controls resolves and the tour can find its items.
        Opening animates the grid row from 0fr to 1fr (no height measuring) and fades the pages in one
        after another. `visibility` takes part in the transition, so a closing section stays visible
        until it has slid shut and is then hidden from screen readers and the keyboard.
      */}
      <div
        id={listId}
        className={cn(
          'grid motion-safe:transition-[grid-template-rows,opacity,visibility] motion-safe:duration-200 motion-safe:ease-out',
          open ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0',
        )}
        style={{ visibility: open ? 'visible' : 'hidden' }}
      >
        <ul className="ml-[1.1875rem] flex min-h-0 flex-col gap-0.5 overflow-hidden border-l border-line-2 pl-1.5">
          {items.map((item, index) => (
            <li
              key={item.id}
              className={cn(
                'first:mt-0.5 motion-safe:transition-[opacity,transform] motion-safe:duration-200 motion-safe:ease-out',
                open ? 'translate-x-0 opacity-100' : '-translate-x-1 opacity-0',
              )}
              style={{ transitionDelay: open ? `${40 + index * 30}ms` : '0ms' }}
            >
              <NavItemLink item={item} nested mark={marks.get(item.id)} onNavigate={onNavigate} />
            </li>
          ))}
        </ul>
      </div>
    </li>
  )
})

/**
 * The workspace navigation: Home, Inbox and Contacts, then sections by use case (E-commerce,
 * Marketing) that expand to their pages, Analytics, and the Workspace section, with Help (the help
 * centre, in a new tab) at the bottom. A section opens by itself when the current page is inside it,
 * and stays as the person last left it.
 */
export function SidebarNav({ onNavigate }: { onNavigate?: () => void }) {
  const { workspaceId, role } = useWorkspace()
  const { pathname } = useLocation()
  // The tree only changes with the role; route changes re-render the nav but don't rebuild it.
  const entries = useMemo(() => visibleNavTree(role), [role])
  const sections = useNavSections()
  const marks = useNavMarks()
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
    // Fills the scroller's height, so Help sits at the bottom, just above the account menu.
    <nav aria-label="Workspace" className="flex min-h-full flex-col">
      <ul className="flex flex-col gap-0.5">
        {entries.map((entry) =>
          entry.kind === 'item' ? (
            <li key={entry.item.id}>
              <NavItemLink item={entry.item} mark={marks.get(entry.item.id)} onNavigate={onNavigate} />
            </li>
          ) : (
            <NavSectionGroup
              key={entry.section.id}
              section={entry.section}
              items={entry.items}
              marks={marks}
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
      <ul className="mt-auto flex flex-col gap-0.5 pt-2">
        <li>
          <HelpCentreLink onNavigate={onNavigate} />
        </li>
      </ul>
    </nav>
  )
}
