import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../../api/client'
import { useWorkspace } from '../../../../lib/workspace'
import { useWorkspaceAlerts } from '../../alerts/api'
import { campaignKeys, type Campaign } from '../api'

/**
 * Who a resend of the campaign's failed contacts (one code, or all) would include and leave out
 * (`GET /api/v1/campaigns/{id}/resend-failed/preview/`). Under the recipients key, so campaign
 * progress refreshes it.
 */
export function useResendPreview(campaignId: string, errorCode: string | null, enabled: boolean) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: campaignKeys.custom(workspaceId, 'recipients', campaignId, 'resend', errorCode ?? ''),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/campaigns/{id}/resend-failed/preview/', {
          params: { path: { id: campaignId }, query: errorCode ? { error_code: errorCode } : {} },
          signal,
        }),
      ),
    enabled,
    staleTime: 0,
  })
}

export function createResend(campaignId: string, errorCode: string | null): Promise<Campaign> {
  return unwrap(
    api.POST('/api/v1/campaigns/{id}/resend-failed/', {
      params: { path: { id: campaignId } },
      body: errorCode ? { error_code: errorCode } : {},
    }),
  )
}

/**
 * Meta's payment problem (131042) is still active: the workspace's `meta_payment` alert, the same
 * rule as the API's `payment_issue_active`. Messages sent before it is fixed fail again.
 */
export function usePaymentIssue(): boolean {
  const alerts = useWorkspaceAlerts()
  return Boolean(alerts.data?.alerts.some((alert) => alert.kind === 'meta_payment'))
}
