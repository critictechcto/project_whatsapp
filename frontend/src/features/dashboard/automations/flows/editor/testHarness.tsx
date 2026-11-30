/** Test helpers for the editor: its route mounted in the dashboard, and an in-memory flows API. */
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router'
import { createQueryClient } from '../../../../../api/queryClient'
import type { RoleEnum } from '../../../../../api/types'
import { db } from '../../../../../mocks/db'
import { server } from '../../../../../mocks/node'
import { ids } from '../../../../../mocks/seed'
import { errorResponse, http, paginate } from '../../../../../mocks/utils'
import { Providers } from '../../../../../test/render'
import { dashboardRoutes } from '../../../router'
import type { Flow, FlowGraph, FlowIssue, FlowPatch } from '../api'

export const workspaceId = ids.sharmaSweets
export const flowId = '7f3c1a2e-5b6d-4e8f-9a01-2b3c4d5e6f70'
export const editorPath = `/app/w/${workspaceId}/automations/flows/${flowId}`

const editorRoute: RouteObject = { path: 'automations/flows/:id', lazy: async () => ({ Component: (await import('./FlowEditorPage')).FlowEditorPage }) }

function withEditor(routes: RouteObject[]): RouteObject[] {
  return routes.map((route) => {
    if (route.path === 'w/:workspaceId') return { ...route, children: [editorRoute, ...(route.children ?? [])] } as RouteObject
    return route.children ? ({ ...route, children: withEditor(route.children) } as RouteObject) : route
  })
}

export function renderEditor(path = editorPath) {
  const router = createMemoryRouter(withEditor(dashboardRoutes), { initialEntries: [path] })
  const queryClient = createQueryClient()
  const user = userEvent.setup()
  const result = render(
    <Providers queryClient={queryClient}>
      <RouterProvider router={router} />
    </Providers>,
  )
  return { ...result, router, queryClient, user }
}

export function setRole(role: RoleEnum) {
  const membership = db.memberships.find((m) => m.workspace_id === workspaceId && m.user_id === ids.demoUser)
  if (!membership) throw new Error('membership missing from seed')
  membership.role = role
}

export const sampleGraph: FlowGraph = {
  nodes: [
    { id: 'start', type: 'start', position: { x: 0, y: 0 }, config: { trigger: 'keyword', keywords: ['menu'], keyword_match: 'exact' } },
    { id: 'ask_question_1', type: 'ask_question', position: { x: 0, y: 200 }, config: { text: 'Which city are you in?', save_to: { kind: 'variable', key: 'city' }, answer_type: 'text', retries: 2 } },
    { id: 'end_1', type: 'end', position: { x: 0, y: 420 }, config: {} },
  ],
  edges: [{ id: 'e1', source: 'start', source_handle: 'next', target: 'ask_question_1' }],
}

export function makeFlow(overrides: Partial<Flow> = {}): Flow {
  return {
    id: flowId,
    name: 'Welcome menu',
    status: 'draft',
    phone_number_id: null,
    draft_graph: sampleGraph,
    priority: 0,
    session_timeout_minutes: 1440,
    published_version: null,
    has_unpublished_changes: true,
    trigger: null,
    keywords: [],
    keyword_match: 'exact',
    run_count: 0,
    live_sessions: 0,
    last_triggered_at: null,
    created_at: '2026-11-01T10:00:00Z',
    updated_at: '2026-11-01T10:00:00Z',
    ...overrides,
  }
}

type PublishResult = { ok: true } | { status: number; code: string; message: string; details?: unknown }

/** An in-memory flow behind the flows endpoints the editor calls; returns what the test can inspect or steer. */
export function mockFlowsApi(flow: Flow = makeFlow()) {
  const state = {
    flow,
    patches: [] as FlowPatch[],
    validation: { valid: true, issues: [] as FlowIssue[] },
    publish: { ok: true } as PublishResult,
  }
  server.use(
    http.get('/api/v1/automations/flows/', ({ request, response }) => response(200).json(paginate(request, [state.flow]))),
    http.get('/api/v1/automations/flows/{id}/', ({ params, response }) =>
      params.id === state.flow.id ? response(200).json(state.flow) : response.untyped(errorResponse(404, 'not_found', 'Not found.')),
    ),
    http.patch('/api/v1/automations/flows/{id}/', async ({ request, response }) => {
      const body = (await request.json()) as FlowPatch
      state.patches.push(body)
      state.flow = { ...state.flow, ...body, draft_graph: (body.draft_graph as FlowGraph | undefined) ?? state.flow.draft_graph, has_unpublished_changes: true }
      return response(200).json(state.flow)
    }),
    http.post('/api/v1/automations/flows/{id}/validate/', ({ response }) => response(200).json(state.validation)),
    http.post('/api/v1/automations/flows/{id}/publish/', ({ response }) => {
      const result = state.publish
      if (!('ok' in result)) return response.untyped(errorResponse(result.status, result.code, result.message, result.details ?? null))
      state.flow = {
        ...state.flow,
        status: 'active',
        has_unpublished_changes: false,
        published_version: { id: '9d8c7b6a-5f4e-4d3c-8b2a-1f0e9d8c7b6a', number: 1, published_at: '2026-11-30T10:00:00Z' },
      }
      return response(200).json(state.flow)
    }),
    http.get('/api/v1/automations/flows/{id}/versions/', ({ request, response }) => response(200).json(paginate(request, []))),
  )
  return state
}
