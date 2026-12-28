import { NavLink } from 'react-router'
import { tabClasses } from '../../../../components/app'
import { useWorkspace } from '../../../../lib/workspace'
import { SendBlockedNotice } from '../../billing/TrialGate'

export function AutomationsNav() {
  const { workspaceId } = useWorkspace()
  const base = `/app/w/${workspaceId}/automations`
  const items = [
    { to: base, label: 'Rules', end: true },
    // Not `end`, so it stays active on the editor and the session log under flows/.
    { to: `${base}/flows`, label: 'Flows', end: false },
    { to: `${base}/business-hours`, label: 'Business hours', end: false },
    { to: `${base}/runs`, label: 'Run log', end: false },
  ]

  return (
    <>
      <nav aria-label="Automation sections" className="flex gap-1 overflow-x-auto border-b border-line">
        {items.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) => tabClasses(isActive)}
          >
            {item.label}
          </NavLink>
        ))}
      </nav>
      {/* Before the trial is paid, rules and flows can be set up but send nothing. */}
      <SendBlockedNotice planEnded="Rules and flows don't send replies until a plan is active.">
        Rules and flows don&apos;t send replies until the trial or a plan is paid.
      </SendBlockedNotice>
    </>
  )
}
