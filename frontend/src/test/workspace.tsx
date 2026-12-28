import type { ReactNode } from 'react'
import { setActiveWorkspaceId } from '../api/client'
import { createQueryClient } from '../api/queryClient'
import type { RoleEnum, Workspace } from '../api/types'
import { WorkspaceContext, workspaceContextValue } from '../lib/workspace'
import { ids } from '../mocks/seed'
import { Providers } from './render'

/** The seeded Sharma Sweets workspace, as the workspace layout provides it. */
export function testWorkspace(role: RoleEnum = 'owner'): Workspace {
  return { id: ids.sharmaSweets, name: 'Sharma Sweets', slug: 'sharma-sweets', time_zone: 'Asia/Kolkata', my_role: role, created_at: '2026-01-01T00:00:00Z' }
}

/**
 * A `wrapper` for `render` that gives a component what the dashboard layout gives it: a query
 * client, toasts and the Sharma Sweets workspace (also as the API client's workspace header).
 * Call `signIn()` first for API calls.
 */
export function workspaceWrapper(role: RoleEnum = 'owner') {
  setActiveWorkspaceId(ids.sharmaSweets)
  const queryClient = createQueryClient()
  const value = workspaceContextValue(testWorkspace(role))
  return function WorkspaceWrapper({ children }: { children: ReactNode }) {
    return (
      <Providers queryClient={queryClient}>
        <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>
      </Providers>
    )
  }
}
