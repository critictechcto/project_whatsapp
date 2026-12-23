import { Lock, Megaphone, Store, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { buttonClasses, PageHeader, PageSpinner } from '../../../components/app'
import { useWorkspace } from '../../../lib/workspace'
import { usePlanFeature, type GatedFeature } from './planFeature'
import { plansWithFeatureLabel } from './plans'
import { usePlans } from './queries'
import { StartTrialButton } from './TrialGate'

/**
 * Plan gates on the client (`apps.billing.entitlements`): areas whose endpoints answer 409
 * `feature_not_available` without a plan feature show an upgrade panel instead of a broken page.
 * The nav item stays visible so the feature can be discovered.
 */

type FeatureCopy = { icon: LucideIcon; title: string; description: string }

const featureCopy: Record<GatedFeature, FeatureCopy> = {
  campaigns: {
    icon: Megaphone,
    title: "Campaigns aren't included in your plan",
    description: 'Send an approved template to many opted-in contacts at once, now or on a schedule, and see who read and replied.',
  },
  commerce: {
    icon: Store,
    title: "Selling on WhatsApp isn't included in your plan",
    description: 'Buyers browse your catalog, order and pay inside the chat, and you manage orders, payments and offer codes here.',
  },
}

/** Shown instead of an area whose plan feature is missing. */
export function FeatureUpgradePanel({ feature }: { feature: GatedFeature }) {
  const { workspaceId, can } = useWorkspace()
  const plans = usePlans()
  const copy = featureCopy[feature]
  const Icon = copy.icon
  const includedIn = plans.data ? plansWithFeatureLabel(plans.data, feature) : null
  const titleId = `${feature}-upgrade-title`
  return (
    <section
      aria-labelledby={titleId}
      className="flex flex-col items-start gap-4 rounded-xl border border-line bg-card p-6 sm:flex-row sm:items-center sm:p-8"
    >
      <div aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg border border-line bg-paper text-accent-2">
        <Icon className="size-5" />
      </div>
      <div className="min-w-0 flex-1">
        <h2 id={titleId} className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
          {copy.title}
        </h2>
        <p className="mt-1 max-w-2xl text-sm text-muted">{copy.description}</p>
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

/** Before the trial or a plan is paid: the area opens once it is. */
export function TrialRequiredPanel({ title }: { title: string }) {
  const { workspaceId, can } = useWorkspace()
  const isOwner = can('owner')
  return (
    <section
      aria-labelledby="trial-required-title"
      className="flex flex-col items-start gap-4 rounded-xl border border-line bg-card p-6 sm:flex-row sm:items-center sm:p-8"
    >
      <div aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-lg border border-line bg-paper text-accent-2">
        <Lock className="size-5" />
      </div>
      <div className="min-w-0 flex-1">
        <h2 id="trial-required-title" className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
          Start your trial to use {title}
        </h2>
        <p className="mt-1 max-w-2xl text-sm text-muted">
          Nothing can be sent and the store stays off until the trial or a plan is paid. You can still look around and connect your
          WhatsApp number.
        </p>
        {!isOwner && <p className="mt-2 text-sm text-muted">Ask the workspace owner to start the trial.</p>}
      </div>
      {isOwner && (
        <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
          <StartTrialButton className="w-full sm:w-auto" />
          <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('secondary', 'md', 'w-full sm:w-auto')}>
            See plans
          </Link>
        </div>
      )}
    </section>
  )
}

/** Renders `children` when the plan includes `feature`, else the page title and an upgrade (or start-trial) panel. */
export function PlanFeatureGate({ feature, title, children }: { feature: GatedFeature; title: string; children: ReactNode }) {
  const state = usePlanFeature(feature)
  if (state === 'pending') return <PageSpinner label="Loading" />
  if (state === 'trial_required') {
    return (
      <div className="mx-auto flex max-w-5xl flex-col gap-6">
        <PageHeader title={title} />
        <TrialRequiredPanel title={title} />
      </div>
    )
  }
  if (state === 'missing') {
    return (
      <div className="mx-auto flex max-w-5xl flex-col gap-6">
        <PageHeader title={title} />
        <FeatureUpgradePanel feature={feature} />
      </div>
    )
  }
  return <>{children}</>
}
