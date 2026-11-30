import { http as mswHttp, type HttpHandler } from 'msw'
import { mockHasFeature } from '../../features/dashboard/billing/mocks'
import { apiUrl, authorize, errorResponse } from '../utils'

/**
 * Plan gates the backend applies before an area's own view (`apps.billing.entitlements`), in front
 * of the area mocks: a workspace whose plan lacks the feature gets 409 `feature_not_available` with
 * `details.feature`; otherwise the request falls through to the area's handler. Which plan a
 * workspace is on comes from the billing mock (`setMockPlan` in tests).
 */

const messages = {
  commerce: 'Selling on WhatsApp is not included in your plan.',
  campaigns: 'Campaigns are not included in your plan.',
} as const

type Feature = keyof typeof messages

function gate(feature: Feature) {
  return ({ request }: { request: Request }) => {
    const ctx = authorize(request)
    // Unauthenticated or non-member requests get their error from the area's own handler.
    if (ctx instanceof Response || mockHasFeature(ctx.workspace.id, feature)) return undefined
    return errorResponse(409, 'feature_not_available', messages[feature], { feature })
  }
}

/** Without `commerce`: the catalog, store, orders and offers endpoints. */
const commercePrefixes = ['catalog', 'store', 'orders', 'offers']

export const entitlementHandlers: HttpHandler[] = [
  ...commercePrefixes.map((prefix) => mswHttp.all(apiUrl(`/api/v1/${prefix}/*`), gate('commerce'))),
  // Without `campaigns`: creating, launching and resuming campaigns (reading them stays allowed).
  mswHttp.post(apiUrl('/api/v1/campaigns/'), gate('campaigns')),
  mswHttp.post(apiUrl('/api/v1/campaigns/:id/launch/'), gate('campaigns')),
  mswHttp.post(apiUrl('/api/v1/campaigns/:id/resume/'), gate('campaigns')),
]
