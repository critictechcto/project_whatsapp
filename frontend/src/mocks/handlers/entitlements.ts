import { http as mswHttp, type HttpHandler } from 'msw'
import { mockHasFeature, mockSendBlockReason } from '../../features/dashboard/billing/mocks'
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

/**
 * The one sending path (`apps.inbox.sending`) refuses with 409 `trial_required` before the trial or a
 * plan is paid (`awaiting_payment`) and `plan_ended` once access has ended (halted, cancelled, expired).
 */
function sendGate({ request }: { request: Request }) {
  const ctx = authorize(request)
  if (ctx instanceof Response) return undefined
  const reason = mockSendBlockReason(ctx.workspace.id)
  if (reason === 'trial_required') return errorResponse(409, 'trial_required', 'Start your trial to send messages.')
  if (reason === 'plan_ended') return errorResponse(409, 'plan_ended', 'Your plan has ended. Choose a plan to reply.')
  return undefined
}

/** Without `commerce`: the catalog, store, orders and offers endpoints. */
const commercePrefixes = ['catalog', 'store', 'orders', 'offers']

export const entitlementHandlers: HttpHandler[] = [
  mswHttp.post(apiUrl('/api/v1/inbox/conversations/:id/messages/'), sendGate),
  ...commercePrefixes.map((prefix) => mswHttp.all(apiUrl(`/api/v1/${prefix}/*`), gate('commerce'))),
  // Without `campaigns`: creating, launching and resuming campaigns (reading them stays allowed).
  mswHttp.post(apiUrl('/api/v1/campaigns/'), gate('campaigns')),
  mswHttp.post(apiUrl('/api/v1/campaigns/:id/launch/'), gate('campaigns')),
  mswHttp.post(apiUrl('/api/v1/campaigns/:id/resume/'), gate('campaigns')),
]
