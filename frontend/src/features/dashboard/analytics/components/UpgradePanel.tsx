import { ChartColumn } from 'lucide-react'
import { Link } from 'react-router'
import { buttonClasses } from '../../../../components/app'
import { useWorkspace } from '../../../../lib/workspace'
import { plansWithFeatureLabel } from '../../billing/plans'
import { usePlans } from '../../billing/queries'

/** Shown instead of the reports when the plan lacks the `analytics` feature (409 `feature_not_available`). */
export function UpgradePanel() {
  const { workspaceId, can } = useWorkspace()
  const plans = usePlans()
  // Offered plans come from the API, so retired plans (legacy Starter lacks analytics) never show here.
  const offered = plans.data ?? []
  const everyPlan = offered.length > 0 && offered.every((plan) => plan.features.includes('analytics'))
  const includedIn = everyPlan ? 'every current plan' : plansWithFeatureLabel(offered, 'analytics')
  return (
    <section
      aria-labelledby="analytics-upgrade-title"
      className="flex flex-col items-start gap-4 rounded-xl border border-line bg-card p-6 sm:flex-row sm:items-center sm:p-8"
    >
      <div aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg border border-line bg-paper text-accent-2">
        <ChartColumn className="size-5" />
      </div>
      <div className="min-w-0 flex-1">
        <h2 id="analytics-upgrade-title" className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
          {includedIn ? `Analytics is included in ${includedIn}` : 'Analytics is not included in your plan'}
        </h2>
        <p className="mt-1 max-w-2xl text-sm text-muted">
          Choose a plan to see reports: delivery, read and reply rates across campaigns, templates and your team, with CSV exports.
          Your current plan doesn&apos;t include analytics.
        </p>
        {!can('admin') && <p className="mt-2 text-sm text-muted">Ask a workspace owner or admin to change the plan.</p>}
      </div>
      {can('admin') && (
        <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('primary', 'md', 'w-full sm:w-auto')}>
          Choose a plan
        </Link>
      )}
    </section>
  )
}
