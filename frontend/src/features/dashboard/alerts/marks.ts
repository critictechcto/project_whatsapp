import type { AlertLevel, WorkspaceAlert } from './api'
import { areaNavItem } from './copy'

const rank: Record<AlertLevel, number> = { urgent: 0, attention: 1, info: 2 }

/** The more serious of two levels. */
export function higherLevel(a: AlertLevel | undefined, b: AlertLevel | undefined): AlertLevel | undefined {
  if (!a) return b
  if (!b) return a
  return rank[a] <= rank[b] ? a : b
}

export type NavMark = { level: AlertLevel; count: number }

/**
 * The mark for each nav item the member can see: the most serious level among its alerts and how
 * many there are. Areas the member can't see get none (`visibleItemIds`).
 */
export function navMarks(alerts: readonly WorkspaceAlert[], visibleItemIds: ReadonlySet<string>): Map<string, NavMark> {
  const marks = new Map<string, NavMark>()
  for (const alert of alerts) {
    const itemId = areaNavItem[alert.area]
    if (!itemId || !visibleItemIds.has(itemId)) continue
    const current = marks.get(itemId)
    marks.set(itemId, { level: higherLevel(current?.level, alert.level)!, count: (current?.count ?? 0) + 1 })
  }
  return marks
}

/** One mark for a group of items (a collapsed section, the phone menu button). */
export function combineMarks(marks: Iterable<NavMark | undefined>): NavMark | undefined {
  let combined: NavMark | undefined
  for (const mark of marks) {
    if (!mark) continue
    combined = { level: higherLevel(combined?.level, mark.level)!, count: (combined?.count ?? 0) + mark.count }
  }
  return combined
}

/** Screen-reader text for a mark: "1 urgent alert", "3 alerts, 1 urgent". */
export function markDescription(mark: NavMark): string {
  const alerts = mark.count === 1 ? '1 alert' : `${mark.count} alerts`
  if (mark.level === 'urgent') return mark.count === 1 ? '1 urgent alert' : `${alerts}, at least one urgent`
  if (mark.level === 'attention') return `${alerts} that need${mark.count === 1 ? 's' : ''} attention`
  return mark.count === 1 ? '1 alert to know about' : `${alerts} to know about`
}
