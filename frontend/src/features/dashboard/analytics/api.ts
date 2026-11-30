/**
 * Every analytics API call lives here, on the typed client (`backend/openapi.yml`); response types are
 * `Schemas['Analytics…']`.
 */
import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { ApiError, isApiError } from '../../../api/errors'
import { workspaceKeys } from '../../../api/queryKeys'
import type { paths } from '../../../api/schema'
import type { Schemas } from '../../../api/types'
import { filenameFromDisposition, saveBlob } from '../../../lib/download'
import { useWorkspace } from '../../../lib/workspace'
import type { DateRange } from './range'

export const analyticsKeys = workspaceKeys('analytics')

/** `report` values of `GET /api/v1/analytics/export/`. */
export type AnalyticsReport = NonNullable<paths['/api/v1/analytics/export/']['get']['parameters']['query']>['report']

type ReportResponses = {
  overview: Schemas['AnalyticsOverview']
  messages: Schemas['AnalyticsMessages']
  templates: Schemas['AnalyticsTemplates']
  campaigns: Schemas['AnalyticsCampaigns']
  team: Schemas['AnalyticsTeam']
  commerce: Schemas['AnalyticsCommerce']
}

type Fetchers = { [K in keyof ReportResponses]: (query: DateRange, signal?: AbortSignal) => Promise<ReportResponses[K]> }

const reportFetchers: Fetchers = {
  overview: (query, signal) => unwrap(api.GET('/api/v1/analytics/overview/', { params: { query }, signal })),
  messages: (query, signal) => unwrap(api.GET('/api/v1/analytics/messages/', { params: { query }, signal })),
  templates: (query, signal) => unwrap(api.GET('/api/v1/analytics/templates/', { params: { query }, signal })),
  campaigns: (query, signal) => unwrap(api.GET('/api/v1/analytics/campaigns/', { params: { query }, signal })),
  team: (query, signal) => unwrap(api.GET('/api/v1/analytics/team/', { params: { query }, signal })),
  commerce: (query, signal) => unwrap(api.GET('/api/v1/analytics/commerce/', { params: { query }, signal })),
}

export function fetchReport<K extends keyof ReportResponses>(report: K, range: DateRange, signal?: AbortSignal): Promise<ReportResponses[K]> {
  const fetcher = reportFetchers[report] as Fetchers[K]
  return fetcher({ from: range.from, to: range.to }, signal)
}

function useReport<K extends keyof ReportResponses>(report: K, range: DateRange, enabled = true) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: analyticsKeys.custom(workspaceId, report, { from: range.from, to: range.to }),
    queryFn: ({ signal }) => fetchReport(report, range, signal),
    enabled,
  })
}

export const useOverview = (range: DateRange) => useReport('overview', range)
export const useMessagesReport = (range: DateRange, enabled = true) => useReport('messages', range, enabled)
export const useTemplatesReport = (range: DateRange, enabled = true) => useReport('templates', range, enabled)
export const useCampaignsReport = (range: DateRange, enabled = true) => useReport('campaigns', range, enabled)
export const useTeamReport = (range: DateRange, enabled = true) => useReport('team', range, enabled)
export const useCommerceReport = (range: DateRange, enabled = true) => useReport('commerce', range, enabled)

export type MetaSpend = Schemas['AnalyticsMetaSpend']

/** Estimated Meta charges for a month (`YYYY-MM`, workspace time zone); any member, any plan. */
export function useMetaSpend(month: string) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: analyticsKeys.custom(workspaceId, 'meta-spend', { month }),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/analytics/meta-spend/', { params: { query: { month } }, signal })),
    staleTime: 60_000,
  })
}

/** 409 `feature_not_available` for a plan feature (`analytics`, `commerce` or, on the campaigns report, `campaigns`). */
export function isFeatureUnavailable(error: unknown, feature: 'analytics' | 'commerce' | 'campaigns'): boolean {
  if (!isApiError(error, 'feature_not_available')) return false
  const details = error.details as { feature?: unknown } | null
  // Details may be omitted; then any 409 `feature_not_available` counts.
  return !details || details.feature === undefined || details.feature === feature
}

export { filenameFromDisposition }

/**
 * Downloads a report as CSV through the authenticated client (the export needs the Bearer token and
 * workspace header, so a plain link would not work) and saves it with the server's file name.
 */
export async function downloadReportCsv(report: AnalyticsReport, range: DateRange): Promise<string> {
  const { data, error, response } = await api.GET('/api/v1/analytics/export/', {
    params: { query: { report, from: range.from, to: range.to } },
    parseAs: 'blob',
  })
  if (!response.ok || !data) throw new ApiError(response.status, error ?? null)
  const filename = filenameFromDisposition(response.headers.get('Content-Disposition')) ?? `upchatz-${report}-${range.from}-${range.to}.csv`
  saveBlob(data, filename)
  return filename
}
