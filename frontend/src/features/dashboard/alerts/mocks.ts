import type { Schemas } from '../../../api/types'
import { db } from '../../../mocks/db'
import { authorize, http, validationError } from '../../../mocks/utils'
import { mockMetaPaymentIssue } from '../analytics/mockMetaSpend'
import { mockHasFeature, mockSendBlockReason } from '../billing/mocks'
import { campaignRecords } from '../campaigns/mockState'
import type { AreaMockHandlers } from '../registry/types'
import { whatsappState } from '../whatsapp/mockState'

type Alert = Schemas['Alert']
type Alerts = Schemas['Alerts']

/**
 * `GET /api/v1/analytics/alerts/`, worked out from the other mocks like the API does from stored
 * state: WhatsApp accounts and numbers, campaigns (with the plan's campaigns feature), the billing
 * mock's subscription, the member's email, and the payment issue hook of the Meta charges mock
 * (`setMockMetaPaymentIssue`). Sharma Sweets starts with its two paused campaigns and a finished one
 * with many failures; Kaveri Dental Clinic has no number connected yet. Template, store and catalog
 * alerts aren't mocked (their seeds have no dates or usage to work them out from); order alerts that
 * didn't reach the seller's WhatsApp show only when a test or the demo sets them
 * (`setMockOrderAlertFailures`).
 */

const MANY_FAILURES_MIN = 10
const MANY_FAILURES_PERCENT = 20
const FINISHED_WINDOW_MS = 14 * 86_400_000
const levelOrder = { urgent: 0, attention: 1, info: 2 } as const
// The API's order (apps/analytics/schema_enums.py ALERT_KINDS).
const kindOrder: Alert['kind'][] = [
  'plan_ended',
  'meta_payment',
  'access_lost',
  'account_restricted',
  'whatsapp_setup_failed',
  'number_not_registered',
  'display_name_not_approved',
  'campaign_paused',
  'email_not_verified',
  'trial_not_started',
  'autopay_failed',
  'number_limited',
  'template_category_limit',
  'template_disabled',
  'template_paused',
  'store_payment_invalid',
  'catalog_problem',
  'order_alert_unsent',
  'quality_low',
  'display_name_declined',
  'trial_ending',
  'plan_ending',
  'campaign_speed_limit',
  'campaign_failures',
  'template_rejected',
  'quality_medium',
  'whatsapp_not_connected',
]

let snapshot: unknown = null
let seen = new Set<string>()
let orderAlertFailures = new Map<string, MockOrderAlertFailures>()
let failureSerial = 0

/** Order alerts that didn't reach the seller's WhatsApp in the last 48 hours (`order_alert_unsent`). */
export type MockOrderAlertFailures = {
  count: number
  /** `network_unknown` when Meta may have delivered one; otherwise Meta's code or `expired`. */
  code: string
  since: string
  /** The newest failure, named by the alert's seen key. */
  newestId: string
}

function reset() {
  if (snapshot !== db.users) {
    snapshot = db.users
    seen = new Set()
    orderAlertFailures = new Map()
  }
}

function seenKeys(): Set<string> {
  reset()
  return seen
}

/**
 * Test and demo hook: order alerts to the seller's WhatsApp that failed recently. Each call is a new
 * newest failure (a new seen key), so the alert shows again for members who had opened Orders.
 */
export function setMockOrderAlertFailures(workspaceId: string, failures: { count: number; code: string } | null) {
  reset()
  if (!failures || failures.count <= 0) {
    orderAlertFailures.delete(workspaceId)
    return
  }
  failureSerial += 1
  orderAlertFailures.set(workspaceId, {
    ...failures,
    since: new Date().toISOString(),
    newestId: `00000000-0000-4000-8000-${failureSerial.toString(16).padStart(12, '0')}`,
  })
}

export function mockAlert(fields: Pick<Alert, 'kind' | 'level' | 'area'> & Partial<Alert>): Alert {
  const subject = fields.subject ?? null
  return {
    key: subject ? `${fields.kind}:${subject.id}` : fields.kind,
    setup: false,
    subject,
    code: '',
    count: 0,
    since: null,
    action_role: 'admin',
    seen_key: '',
    campaigns: [],
    ...fields,
  }
}

export function mockAlerts(workspaceId: string, userId: string): Alerts {
  const alerts: Alert[] = []
  const { accounts, numbers } = whatsappState()
  const wabas = accounts.filter((account) => account.workspace_id === workspaceId && account.status !== 'disconnected')
  const phones = numbers.filter((number) => number.workspace_id === workspaceId && wabas.some((waba) => waba.id === number.waba))

  const payment = mockMetaPaymentIssue(workspaceId)
  if (payment > 0 && wabas[0]) {
    const waba = wabas[0]
    alerts.push(mockAlert({ kind: 'meta_payment', level: 'urgent', area: 'whatsapp', code: '131042', count: payment, subject: { type: 'waba', id: waba.id, name: waba.name } }))
  }
  for (const waba of wabas) {
    if (waba.status === 'restricted' || waba.status === 'disabled') {
      alerts.push(mockAlert({ kind: 'account_restricted', level: 'urgent', area: 'whatsapp', subject: { type: 'waba', id: waba.id, name: waba.name } }))
    }
  }
  for (const phone of phones) {
    const subject = { type: 'phone_number' as const, id: phone.id, name: phone.display_phone_number }
    if (phone.registration_status === 'failed' && !phone.is_coexistence) alerts.push(mockAlert({ kind: 'number_not_registered', level: 'urgent', area: 'whatsapp', subject }))
    if (phone.quality_rating === 'RED') alerts.push(mockAlert({ kind: 'quality_low', level: 'attention', area: 'whatsapp', subject }))
    else if (phone.quality_rating === 'YELLOW') alerts.push(mockAlert({ kind: 'quality_medium', level: 'info', area: 'whatsapp', subject }))
  }
  if (phones.length === 0) alerts.push(mockAlert({ kind: 'whatsapp_not_connected', level: 'info', area: 'whatsapp', setup: true }))

  // Billing (the billing mock's subscription) and the member's own email.
  const block = mockSendBlockReason(workspaceId)
  if (block === 'trial_required') alerts.push(mockAlert({ kind: 'trial_not_started', level: 'attention', area: 'billing', setup: true, action_role: 'owner' }))
  if (block === 'plan_ended') alerts.push(mockAlert({ kind: 'plan_ended', level: 'urgent', area: 'billing', action_role: 'owner' }))
  if (!db.users.find((user) => user.id === userId)?.email_verified_at) {
    alerts.push(mockAlert({ kind: 'email_not_verified', level: 'attention', area: 'account', setup: true, action_role: 'viewer' }))
  }

  const now = Date.now()
  const campaigns = mockHasFeature(workspaceId, 'campaigns')
  for (const { workspaceId: owner, campaign, recipients } of campaignRecords()) {
    if (owner !== workspaceId || !campaigns) continue
    const subject = { type: 'campaign' as const, id: campaign.id, name: campaign.name }
    // Paused by a problem: a reason in last_error that isn't the per-user marketing limit note (131049).
    if (campaign.status === 'paused' && campaign.last_error && campaign.last_error_code !== '131049') {
      alerts.push(mockAlert({ kind: 'campaign_paused', level: 'urgent', area: 'campaigns', code: campaign.last_error_code, subject, since: campaign.updated_at }))
    }
    if (campaign.status === 'running' || campaign.status === 'paused') {
      const speed = recipients.filter((recipient) => recipient.status === 'failed' && recipient.error_code === '130429').length
      if (speed) alerts.push(mockAlert({ kind: 'campaign_speed_limit', level: 'attention', area: 'campaigns', code: '130429', count: speed, subject }))
    }
    const finishedAt = campaign.completed_at ? new Date(campaign.completed_at).getTime() : 0
    const { failed, total, skipped } = campaign.stats
    const seenKey = `campaign_failures:${campaign.id}`
    if (
      (campaign.status === 'completed' || campaign.status === 'failed') &&
      now - finishedAt <= FINISHED_WINDOW_MS &&
      failed >= MANY_FAILURES_MIN &&
      failed * 100 >= MANY_FAILURES_PERCENT * Math.max(total - skipped, 1) &&
      !seenKeys().has(`${workspaceId}:${userId}:${seenKey}`)
    ) {
      const codes = new Map<string, number>()
      for (const recipient of recipients) if (recipient.status === 'failed') codes.set(recipient.error_code, (codes.get(recipient.error_code) ?? 0) + 1)
      const top = [...codes].sort((a, b) => b[1] - a[1] || b[0].localeCompare(a[0]))[0]?.[0] ?? ''
      alerts.push(
        mockAlert({ kind: 'campaign_failures', level: 'attention', area: 'campaigns', code: top, count: failed, subject, since: campaign.completed_at, action_role: 'viewer', seen_key: seenKey }),
      )
    }
  }

  // Order alerts that didn't reach the seller's WhatsApp (`setMockOrderAlertFailures`), with commerce.
  reset()
  const orderFailures = orderAlertFailures.get(workspaceId)
  const orderSeenKey = orderFailures ? `order_alert_unsent:${orderFailures.newestId}` : ''
  if (orderFailures && mockHasFeature(workspaceId, 'commerce') && !seenKeys().has(`${workspaceId}:${userId}:${orderSeenKey}`)) {
    alerts.push(
      mockAlert({
        kind: 'order_alert_unsent',
        level: 'attention',
        area: 'orders',
        code: orderFailures.code,
        count: orderFailures.count,
        since: orderFailures.since,
        action_role: 'viewer',
        seen_key: orderSeenKey,
      }),
    )
  }

  // Like the API: a campaign paused by Meta's payment problem joins the payment alert.
  const paymentAlert = alerts.find((alert) => alert.kind === 'meta_payment')
  const folded = alerts.filter((alert) => {
    if (!paymentAlert || alert.kind !== 'campaign_paused' || alert.code !== '131042' || !alert.subject) return true
    paymentAlert.campaigns.push(alert.subject)
    return false
  })
  const time = (alert: Alert) => (alert.since ? new Date(alert.since).getTime() : 0)
  folded.sort(
    (a, b) => levelOrder[a.level] - levelOrder[b.level] || kindOrder.indexOf(a.kind) - kindOrder.indexOf(b.kind) || time(b) - time(a),
  )
  alerts.splice(0, alerts.length, ...folded)
  return { alerts, whatsapp_account_count: wabas.length }
}

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/analytics/alerts/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    return response(200).json(mockAlerts(ctx.workspace.id, ctx.user.id))
  }),

  http.post('/api/v1/analytics/alerts/seen/', async ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json().catch(() => null)) as { key?: unknown } | null
    const key = typeof body?.key === 'string' ? body.key : ''
    if (!/^(campaign_failures|template_rejected|order_alert_unsent):[0-9a-f-]{1,64}$/.test(key)) return response.untyped(validationError({ key: ['Use the seen_key of an alert.'] }))
    seenKeys().add(`${ctx.workspace.id}:${ctx.user.id}:${key}`)
    return response(204).empty()
  }),
]
