import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'
import { api, logoutRequest, setActiveWorkspaceId, unwrap } from '../../../api/client'
import { queryKeys } from '../../../api/queryKeys'
import type { Me } from '../../../api/types'
import { resetRefreshState } from '../../../lib/auth/refresh'
import { tokenStore } from '../../../lib/auth/tokens'

export const LAST_WORKSPACE_KEY = 'upchatz.lastWorkspace'

export function readLastWorkspace(): string | null {
  try {
    return window.localStorage.getItem(LAST_WORKSPACE_KEY)
  } catch {
    return null
  }
}

export function writeLastWorkspace(workspaceId: string) {
  try {
    window.localStorage.setItem(LAST_WORKSPACE_KEY, workspaceId)
  } catch {
    // ignore
  }
}

/**
 * True while this tab holds an access token or the session marker says a session may exist (the
 * first API call then refreshes from the HttpOnly cookie). Re-renders on login/logout in any tab.
 */
export function useHasSession(): boolean {
  return useSyncExternalStore(tokenStore.subscribe, tokenStore.hasSession, () => false)
}

export function meQueryOptions() {
  return {
    queryKey: queryKeys.me,
    queryFn: ({ signal }: { signal: AbortSignal }) => unwrap(api.GET('/api/v1/auth/me/', { signal })),
    staleTime: 60_000,
  }
}

/**
 * The signed-in user with their workspace memberships. While their email is unconfirmed, coming back
 * to this tab always re-reads them: they may have opened the link in another browser or on a phone.
 */
export function useMe() {
  const hasSession = useHasSession()
  return useQuery({
    ...meQueryOptions(),
    enabled: hasSession,
    refetchOnWindowFocus: (query) => (query.state.data && !query.state.data.email_verified_at ? 'always' : true),
  })
}

/** Re-reads the signed-in user now and returns them. Rejects when the API can't be reached. */
export async function refreshMe(queryClient: QueryClient): Promise<Me | undefined> {
  await queryClient.refetchQueries({ queryKey: queryKeys.me }, { throwOnError: true })
  return queryClient.getQueryData<Me>(queryKeys.me)
}

/** Stores the access token from login/register (the API set the refresh cookie) and primes the `me` query. */
export async function startSession(queryClient: QueryClient, access: string): Promise<Me> {
  queryClient.clear()
  tokenStore.set(access)
  return queryClient.fetchQuery(meQueryOptions())
}

/** Local logout without calling the API (other tab logged out, session revoked, refresh rejected). */
export function endSessionLocally(queryClient: QueryClient) {
  tokenStore.clear()
  resetRefreshState()
  setActiveWorkspaceId(null)
  queryClient.clear()
}

export function useLogout() {
  const queryClient = useQueryClient()
  return async () => {
    // Best effort: blacklist the cookie's refresh token and clear the cookie. Log out locally
    // (and in every other tab) even if this fails.
    await logoutRequest().catch(() => undefined)
    endSessionLocally(queryClient)
  }
}

/** Validates a `?next=` value: only paths inside the app, never other origins. */
export function safeNext(next: string | null): string | null {
  if (!next || !next.startsWith('/app') || next.startsWith('//')) return null
  return next
}
