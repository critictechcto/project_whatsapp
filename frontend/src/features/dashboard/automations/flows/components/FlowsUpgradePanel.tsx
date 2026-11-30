import { GitBranch } from 'lucide-react'
import { Link } from 'react-router'
import { buttonClasses } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { plansWithFeatureLabel } from '../../../billing/plans'
import { usePlans } from '../../../billing/queries'

/** Shown when the plan lacks `chatbot_flows` (409 `feature_not_available` on publish and activate). */
export function FlowsUpgradePanel() {
  const { workspaceId, can } = useWorkspace()
  const plans = usePlans()
  const includedIn = plans.data ? plansWithFeatureLabel(plans.data, 'chatbot_flows') : null
  return (
    <section
      aria-labelledby="flows-upgrade-title"
      className="flex flex-col items-start gap-4 rounded-xl border border-line bg-card p-6 sm:flex-row sm:items-center sm:p-8"
    >
      <div aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg border border-line bg-paper text-accent-2">
        <GitBranch className="size-5" />
      </div>
      <div className="min-w-0 flex-1">
        <h2 id="flows-upgrade-title" className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
          Chatbot flows aren&apos;t included in your plan
        </h2>
        <p className="mt-1 max-w-2xl text-sm text-muted">
          Flows ask questions, wait for replies and branch on what customers pick. Without them, flows can&apos;t be published or turned on,
          and running ones stop at their next step. Your rules keep working.
        </p>
        {includedIn && <p className="mt-2 text-sm text-ink-2">Included in {includedIn}.</p>}
        {!can('admin') && <p className="mt-2 text-sm text-muted">Ask a workspace owner or admin to change the plan.</p>}
      </div>
      {can('admin') && (
        <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('primary', 'md', 'w-full sm:w-auto')}>
          Compare plans
        </Link>
      )}
    </section>
  )
}
