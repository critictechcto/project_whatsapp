import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { useWorkspace } from '../../../lib/workspace'
import { campaignKeys } from './api'

/**
 * The campaign's failure reasons, counted by the API over every failed recipient. Loaded only when
 * something failed; shared by the "Why messages failed" section and the Failed total (same query key).
 */
export function useFailureReasons(campaignId: string, failed: number) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    // Under the recipients key, so campaign progress refreshes it with the table.
    queryKey: campaignKeys.custom(workspaceId, 'recipients', campaignId, 'failure-reasons'),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/campaigns/{id}/failure-reasons/', { params: { path: { id: campaignId } }, signal })),
    enabled: failed > 0,
  })
}
