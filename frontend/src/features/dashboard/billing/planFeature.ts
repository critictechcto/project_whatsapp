import { createElement, type ComponentType } from 'react'
import { useSubscription } from './queries'

/** Plan features whose areas show an upgrade panel when missing (`PlanFeatureGate`). */
export type GatedFeature = 'campaigns' | 'commerce'

/** Entitled statuses, as in the backend's `entitlements.has_feature`. */
const ENTITLED: readonly string[] = ['trialing', 'active', 'pending']

/** `trial_required`: the workspace hasn't paid for its trial or a plan yet (`awaiting_payment`), so no feature is on. */
export type PlanFeatureState = 'pending' | 'included' | 'missing' | 'trial_required'

/**
 * Whether the workspace's plan includes a feature. Fails open (`included`) when the subscription
 * can't be loaded: the API still enforces the gate.
 */
export function usePlanFeature(feature: string): PlanFeatureState {
  const subscription = useSubscription()
  if (subscription.isPending) return 'pending'
  if (subscription.isError) return 'included'
  const { status, plan } = subscription.data
  if (status === 'awaiting_payment') return 'trial_required'
  return ENTITLED.includes(status) && plan.features.includes(feature) ? 'included' : 'missing'
}

/** A route component wrapped in `PlanFeatureGate`, for an area's `routes.tsx` (loaded with the page). */
export async function withPlanFeature(feature: GatedFeature, title: string, page: Promise<ComponentType>): Promise<{ Component: ComponentType }> {
  const [Page, { PlanFeatureGate }] = await Promise.all([page, import('./PlanFeatureGate')])
  function Gated() {
    return createElement(PlanFeatureGate, { feature, title, children: createElement(Page) })
  }
  Gated.displayName = `WithPlanFeature(${Page.displayName ?? Page.name})`
  return { Component: Gated }
}
