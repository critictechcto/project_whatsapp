import type { ReactNode } from 'react'
import { NavLink } from 'react-router'
import { PageHeader, tabClasses } from '../../../../components/app'
import { helpUrl } from '../../../../config/site'
import { useWorkspace } from '../../../../lib/workspace'

/** The developer guide in the help centre: its overview, and the pages the API area links to. */
export const API_GUIDE_SLUG = 'developer-api'
export const API_GUIDE_PAGES = {
  createKey: 'api-create-key',
  send: 'api-send-message',
  activity: 'api-activity-and-limits',
  security: 'api-key-security',
} as const

/** The API area's page frame: one heading, the section tabs, then the section. */
export function DeveloperFrame({ actions, children }: { actions?: ReactNode; children: ReactNode }) {
  const { workspaceId } = useWorkspace()
  const base = `/app/w/${workspaceId}/developer`
  const items = [
    { to: base, label: 'Keys', end: true },
    { to: `${base}/activity`, label: 'Activity', end: false },
  ]
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="API"
        description={
          <>
            Let your own website or app send approved WhatsApp templates, such as a welcome message when someone signs up.{' '}
            <a
              href={helpUrl(API_GUIDE_SLUG)}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-accent-2 underline underline-offset-2 hover:text-accent"
            >
              Read the developer guide
            </a>
          </>
        }
        actions={actions}
      />
      <nav aria-label="API sections" className="flex gap-1 overflow-x-auto border-b border-line">
        {items.map((item) => (
          <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => tabClasses(isActive)}>
            {item.label}
          </NavLink>
        ))}
      </nav>
      {children}
    </div>
  )
}
