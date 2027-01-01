import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { useCursorQuery } from '../../../api/pagination'
import { workspaceKeys } from '../../../api/queryKeys'
import { useWorkspace } from '../../../lib/workspace'
import type { ApiKey, ApiKeyCreated, ApiRequestOutcome, ApiRequestRow, ApiSettings } from './types'

/** Query keys for this area: `['ws', workspaceId, 'developer', ...]`. The full key of a new API key is never cached. */
export const developerKeys = workspaceKeys('developer')

export function useApiKeys() {
  const { workspaceId } = useWorkspace()
  return useQuery<ApiKey[]>({
    queryKey: developerKeys.custom(workspaceId, 'keys'),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/developer/keys/', { signal })),
  })
}

export function useApiSettings() {
  const { workspaceId } = useWorkspace()
  return useQuery<ApiSettings>({
    queryKey: developerKeys.custom(workspaceId, 'settings'),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/developer/settings/', { signal })),
  })
}

export type ActivityFilters = { outcome: ApiRequestOutcome | ''; ip: string }

export function useApiActivity(filters: ActivityFilters) {
  const { workspaceId } = useWorkspace()
  return useCursorQuery<ApiRequestRow>({
    queryKey: developerKeys.list(workspaceId, filters),
    queryFn: ({ cursor, signal }) =>
      unwrap(
        api.GET('/api/v1/developer/requests/', {
          params: { query: { cursor, outcome: filters.outcome || undefined, ip: filters.ip || undefined } },
          signal,
        }),
      ),
  })
}

/**
 * Creates a key. Called directly (not through a mutation) so the one response holding the full key
 * is never kept in the react-query cache; the caller keeps it in component state only.
 */
export function createApiKey(name: string): Promise<ApiKeyCreated> {
  return unwrap(api.POST('/api/v1/developer/keys/', { body: { name } }))
}

export function cancelApiKey(id: string): Promise<ApiKey> {
  return unwrap(api.POST('/api/v1/developer/keys/{id}/cancel/', { params: { path: { id } } }))
}

export function updateDailyLimit(dailyLimit: number): Promise<ApiSettings> {
  return unwrap(api.PATCH('/api/v1/developer/settings/', { body: { daily_limit: dailyLimit } }))
}
