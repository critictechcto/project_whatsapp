/**
 * Chatbot flows API (docs/contracts/flows.md). Shared by the editor (`editor/`) and the flow pages;
 * lead-owned — request changes instead of editing it on a feature branch.
 */
import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../../api/client'
import { workspaceKeys } from '../../../../api/queryKeys'
import type { Schemas } from '../../../../api/types'

export type Flow = Schemas['Flow']
export type FlowWrite = Schemas['FlowRequest']
export type FlowPatch = Schemas['PatchedFlowRequest']
export type FlowGraph = Schemas['FlowGraph']
export type FlowNode = Schemas['FlowNode']
export type FlowEdge = Schemas['FlowEdge']
export type FlowNodeType = Schemas['FlowNodeTypeEnum']
export type FlowStatus = Schemas['FlowStatusEnum']
export type FlowTrigger = Schemas['FlowTriggerEnum']
export type FlowIssue = Schemas['FlowIssue']
export type FlowValidation = Schemas['FlowValidation']
export type FlowVersion = Schemas['FlowVersion']
export type FlowSession = Schemas['FlowSession']
export type FlowSessionDetail = Schemas['FlowSessionDetail']
export type FlowSessionStatus = Schemas['FlowSessionStatusEnum']
export type FlowSessionSource = Schemas['FlowSessionSourceEnum']
export type FlowStep = Schemas['FlowStep']
export type FlowStepStatus = Schemas['FlowStepStatusEnum']

export const flowKeys = workspaceKeys('automation-flows')
export const flowSessionKeys = workspaceKeys('automation-flow-sessions')

export const LIVE_SESSION_STATUSES: readonly FlowSessionStatus[] = ['active', 'waiting_reply', 'waiting_timer']

export function flowsListKey(workspaceId: string) {
  return flowKeys.list(workspaceId, { page_size: 100 })
}

/** Every flow, by priority then age. Workspaces have a handful, so one page is enough. */
export function useFlows(workspaceId: string) {
  return useQuery({
    queryKey: flowsListKey(workspaceId),
    queryFn: async ({ signal }) =>
      sortFlows((await unwrap(api.GET('/api/v1/automations/flows/', { params: { query: { page_size: 100 } }, signal }))).results),
  })
}

export function sortFlows(flows: readonly Flow[]): Flow[] {
  return [...flows].sort((a, b) => (a.priority ?? 0) - (b.priority ?? 0) || a.created_at.localeCompare(b.created_at))
}

export function useFlow(workspaceId: string, id: string | undefined) {
  return useQuery({
    queryKey: flowKeys.detail(workspaceId, id ?? ''),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/automations/flows/{id}/', { params: { path: { id: id ?? '' } }, signal })),
    enabled: Boolean(id),
  })
}

export function useFlowVersions(workspaceId: string, id: string, enabled = true) {
  return useQuery({
    queryKey: flowKeys.custom(workspaceId, 'versions', id),
    queryFn: async ({ signal }) =>
      (await unwrap(api.GET('/api/v1/automations/flows/{id}/versions/', { params: { path: { id }, query: { page_size: 100 } }, signal })))
        .results,
    enabled,
  })
}

export function useFlowSession(workspaceId: string, id: string | undefined) {
  return useQuery({
    queryKey: flowSessionKeys.detail(workspaceId, id ?? ''),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/automations/flow-sessions/{id}/', { params: { path: { id: id ?? '' } }, signal })),
    enabled: Boolean(id),
  })
}

// Plain request helpers for mutations (callers wrap them in useMutation and invalidate `flowKeys`).

export const flowRequests = {
  create: (body: FlowWrite) => unwrap(api.POST('/api/v1/automations/flows/', { body })),
  update: (id: string, body: FlowPatch) => unwrap(api.PATCH('/api/v1/automations/flows/{id}/', { params: { path: { id } }, body })),
  remove: (id: string) => unwrap(api.DELETE('/api/v1/automations/flows/{id}/', { params: { path: { id } } })),
  validate: (id: string) => unwrap(api.POST('/api/v1/automations/flows/{id}/validate/', { params: { path: { id } } })),
  publish: (id: string) => unwrap(api.POST('/api/v1/automations/flows/{id}/publish/', { params: { path: { id } } })),
  pause: (id: string) => unwrap(api.POST('/api/v1/automations/flows/{id}/pause/', { params: { path: { id } } })),
  activate: (id: string) => unwrap(api.POST('/api/v1/automations/flows/{id}/activate/', { params: { path: { id } } })),
  restore: (id: string, versionId: string) =>
    unwrap(api.POST('/api/v1/automations/flows/{id}/restore/', { params: { path: { id } }, body: { version_id: versionId } })),
  test: (id: string, contactId: string) =>
    unwrap(api.POST('/api/v1/automations/flows/{id}/test/', { params: { path: { id } }, body: { contact_id: contactId } })),
  endSession: (id: string) => unwrap(api.POST('/api/v1/automations/flow-sessions/{id}/end/', { params: { path: { id } } })),
}

/** The `details.issues` of a 400 `flow_invalid` publish error, else null. */
export function flowIssuesFromError(error: unknown): FlowIssue[] | null {
  if (typeof error !== 'object' || error === null) return null
  const { code, details } = error as { code?: unknown; details?: unknown }
  if (code !== 'flow_invalid' || typeof details !== 'object' || details === null) return null
  const issues = (details as { issues?: unknown }).issues
  return Array.isArray(issues) ? (issues as FlowIssue[]) : null
}
