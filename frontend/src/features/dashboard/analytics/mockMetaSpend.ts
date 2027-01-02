/**
 * Mock `GET /api/v1/analytics/meta-spend/` (docs/contracts/analytics.md, "GET meta-spend/"): an
 * estimate of what Meta bills the workspace's own WABA for a month, per connected number and
 * category. Deterministic per workspace, number and month; the current month is scaled to the days
 * so far. `payment_issue` is 0 unless a test or the demo sets it with `setMockMetaPaymentIssue`.
 */
import type { Schemas } from '../../../api/types'
import { db } from '../../../mocks/db'
import { mockMetaRates } from '../../../mocks/plans'
import { phoneNumbersFor } from '../whatsapp/mockState'

type MetaSpend = Schemas['AnalyticsMetaSpend']
type MetaSpendNumber = Schemas['AnalyticsMetaSpendNumber']
type MetaSpendCategory = Schemas['AnalyticsMetaSpendCategory']

/** How far back `month` may go, like the API. */
export const META_SPEND_MAX_MONTHS_BACK = 12

const rates: Record<string, string> = {
  marketing: mockMetaRates.marketing,
  utility: mockMetaRates.utility,
  authentication: mockMetaRates.authentication,
  service: mockMetaRates.service,
}

let snapshot: unknown = null
let paymentIssues = new Map<string, number>()

function issues(): Map<string, number> {
  if (snapshot !== db.users) {
    snapshot = db.users
    paymentIssues = new Map()
  }
  return paymentIssues
}

/** Test and demo hook: messages that failed with Meta error 131042 in the last 7 days. */
export function setMockMetaPaymentIssue(workspaceId: string, failedLast7Days: number) {
  issues().set(workspaceId, failedLast7Days)
}

/** The messages set by `setMockMetaPaymentIssue`; above 0, the mock alerts show the payment alert too. */
export function mockMetaPaymentIssue(workspaceId: string): number {
  return issues().get(workspaceId) ?? 0
}

/** Deterministic 0–1 from a string key (FNV-1a). */
function rand(key: string): number {
  let h = 2166136261
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  h ^= h >>> 13
  return (h >>> 0) / 4294967296
}

/** Rupees per message × messages → paise, rounded half up like the API. */
function estimate(billable: number, rate: string): number {
  return Math.round(billable * Number(rate) * 100)
}

function daysIn(month: string): number {
  const [year, monthIndex] = month.split('-').map(Number)
  return new Date(Date.UTC(year, monthIndex, 0)).getUTCDate()
}

function category(name: string, messages: number, billable: number, unknown: number): MetaSpendCategory {
  return { category: name, messages, billable, unknown, estimated_paise: estimate(billable, rates[name] ?? '0') }
}

function numberUsage(workspaceId: string, phone: { id: string; display_phone_number: string }, month: string, share: number): MetaSpendNumber {
  const key = `${workspaceId}:${phone.id}:${month}`
  const scale = (base: number, salt: string) => Math.round(base * share * (0.75 + rand(`${key}:${salt}`) * 0.5))
  const marketing = scale(2400, 'marketing')
  const utility = scale(820, 'utility')
  const authentication = scale(60, 'authentication')
  const service = scale(880, 'service')
  // The current month still has messages whose pricing Meta hasn't reported yet.
  const pending = share < 1 ? Math.min(14, marketing) : 0
  const free = mockMetaRates.free_service_per_number
  const categories = [
    category('marketing', marketing, Math.round((marketing - pending) * 0.97), pending),
    // Utility templates inside an open customer service window are free.
    category('utility', utility, Math.round(utility * 0.58), 0),
    category('authentication', authentication, authentication, 0),
    category('service', service, Math.max(0, service - free), 0),
  ]
  return {
    phone_number_id: phone.id,
    display_phone_number: phone.display_phone_number,
    categories,
    service_free_used: Math.min(service, free),
    estimated_paise: categories.reduce((sum, row) => sum + row.estimated_paise, 0),
  }
}

/** The report for `month` (`YYYY-MM`, already validated); `today` is `YYYY-MM-DD` in the workspace zone. */
export function metaSpend(workspaceId: string, month: string, today: string, timeZone: string): MetaSpend {
  const current = today.slice(0, 7)
  const share = month === current ? Number(today.slice(8, 10)) / daysIn(month) : 1
  const numbers = phoneNumbersFor(workspaceId).map((phone) => numberUsage(workspaceId, phone, month, share))
  const failed = issues().get(workspaceId) ?? 0
  return {
    month,
    time_zone: timeZone,
    rates_as_of: mockMetaRates.as_of,
    free_service_per_number: mockMetaRates.free_service_per_number,
    rates,
    numbers,
    total_estimated_paise: numbers.reduce((sum, row) => sum + row.estimated_paise, 0),
    payment_issue: {
      failed_last_7_days: failed,
      last_failed_at: failed > 0 ? new Date(Date.now() - 3 * 3_600_000).toISOString() : null,
      // The mock has no later accepted message, so a failure still counts as unresolved.
      active: failed > 0,
    },
  }
}

/** Field errors for `month`, like the API's 400 `invalid`, or null when it's valid. */
export function metaSpendMonthError(month: string, today: string): string | null {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return 'Use the format YYYY-MM.'
  const current = today.slice(0, 7)
  if (month > current) return "The month can't be in the future."
  const [year, monthIndex] = current.split('-').map(Number)
  const [askedYear, askedMonth] = month.split('-').map(Number)
  if ((year - askedYear) * 12 + (monthIndex - askedMonth) > META_SPEND_MAX_MONTHS_BACK) {
    return `The month can be at most ${META_SPEND_MAX_MONTHS_BACK} months back.`
  }
  return null
}
