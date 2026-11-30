import type { Schemas } from '../../../api/types'
import { db } from '../../../mocks/db'
import { ids, seedPhoneNumber } from '../../../mocks/seed'
import { authorize, errorResponse, http, mockDelay, notFound, nowIso, paginate, validationError, type WorkspaceContext } from '../../../mocks/utils'
import { mockHasFeature } from '../billing/mocks'
import type { AreaMockHandlers } from '../registry/types'
import {
  automationState,
  defaultFlowGraph,
  flowContact,
  flowConversationFor,
  hoursFor,
  LIVE_FLOW_SESSION,
  workspaceTimeZone,
  type FlowRecord,
  type FlowSessionRecord,
  type MockRule,
} from './mockState'

type RuleBody = Partial<Schemas['AutomationRuleRequest']>

const TRIGGERS: readonly string[] = ['keyword', 'first_inbound', 'new_contact', 'outside_business_hours']
const TIME = /^([01]\d|2[0-3]):[0-5]\d$/

/** Required config keys per action type, as in the backend's `ACTION_CONFIG_KEYS`. */
const CONFIG_KEYS: Record<string, readonly string[]> = {
  send_text: ['text'],
  send_template: ['template_id'],
  add_tags: ['tag_ids'],
  assign: ['user_id'],
  close_conversation: [],
  send_shop_menu: [],
  send_catalog: [],
  send_collection: ['collection_id'],
  send_opt_in_request: ['text'],
  start_flow: ['flow_id'],
}

function isBlank(value: unknown) {
  return value === undefined || value === null || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && value.length === 0)
}

function validateRule(ctx: WorkspaceContext, body: RuleBody): Record<string, unknown> {
  const errors: Record<string, unknown> = {}
  const name = body.name?.trim() ?? ''
  if (!name) errors.name = ['This field may not be blank.']
  else if (name.length > 120) errors.name = ['Ensure this field has no more than 120 characters.']

  if (!body.trigger || !TRIGGERS.includes(body.trigger)) errors.trigger = ['Choose a valid trigger.']

  const keywords = (body.keywords ?? []).filter((keyword) => keyword.trim())
  if (body.trigger === 'keyword' && keywords.length === 0) errors.keywords = ['Add at least one keyword for the keyword trigger.']
  else if (keywords.length > 50) errors.keywords = ['Use at most 50 keywords.']

  const actions = body.actions ?? []
  if (actions.length === 0) errors.actions = ['Add at least one action.']
  else if (actions.length > 5) errors.actions = ['A rule can have at most 5 actions.']
  else {
    const actionErrors = actions.map((action) => {
      const keys = CONFIG_KEYS[action.type]
      if (!keys) return { type: ['Unknown action type.'] }
      const missing = keys.filter((key) => isBlank(action.config?.[key]))
      return missing.length ? { config: [`${action.type} needs: ${missing.join(', ')}.`] } : {}
    })
    if (actionErrors.some((error) => Object.keys(error).length > 0)) errors.actions = actionErrors
  }

  if (body.cooldown_minutes !== undefined && (!Number.isInteger(body.cooldown_minutes) || body.cooldown_minutes < 0)) {
    errors.cooldown_minutes = ['Ensure this value is greater than or equal to 0.']
  }
  if (!errors.actions) {
    const flowErrors = actions.map((action) => {
      if (action.type !== 'start_flow') return {}
      const flowId = action.config?.flow_id
      return typeof flowId === 'string' && findFlow(ctx.workspace.id, flowId) ? {} : { config: ['Choose a flow of this workspace.'] }
    })
    if (flowErrors.some((error) => Object.keys(error).length > 0)) errors.actions = flowErrors
  }

  if (body.phone_number_id && !isWorkspaceNumber(ctx, body.phone_number_id)) {
    errors.phone_number_id = ['Choose a number connected to this workspace.']
  }
  return errors
}

function isWorkspaceNumber(ctx: WorkspaceContext, id: string) {
  return ctx.workspace.id === ids.sharmaSweets && id === seedPhoneNumber.id
}

/* ---------- Chatbot flows (docs/contracts/flows.md) ---------- */

type FlowBody = Partial<Schemas['FlowRequest']>
type FlowGraph = Schemas['FlowGraph']
type FlowIssue = Schemas['FlowIssue']

const NODE_TYPES: readonly string[] = [
  'start', 'send_message', 'send_buttons', 'send_list', 'ask_question', 'condition', 'add_tags', 'remove_tags', 'set_contact_field',
  'assign', 'handover', 'opt_in_request', 'send_template', 'send_store', 'wait', 'go_to_flow', 'end',
]
const GRAPH_ID = /^[A-Za-z0-9_-]{1,40}$/
const NEXT_ONLY: readonly string[] = ['start', 'send_message', 'add_tags', 'remove_tags', 'set_contact_field', 'assign', 'send_template', 'wait']

function findFlow(workspaceId: string, id: string) {
  return automationState().flows.find((record) => record.workspaceId === workspaceId && record.flow.id === id)
}

function findSession(workspaceId: string, id: string) {
  return automationState().sessions.find((record) => record.workspaceId === workspaceId && record.session.id === id)
}

function presentFlow(record: FlowRecord): Schemas['Flow'] {
  const live = automationState().sessions.filter(
    ({ session }) => session.flow.id === record.flow.id && LIVE_FLOW_SESSION.includes(session.status),
  ).length
  return { ...record.flow, draft_graph: structuredClone(record.flow.draft_graph), live_sessions: live }
}

function presentSession(record: FlowSessionRecord, withSteps: true): Schemas['FlowSessionDetail']
function presentSession(record: FlowSessionRecord, withSteps: false): Schemas['FlowSession']
function presentSession(record: FlowSessionRecord, withSteps: boolean) {
  const { steps, ...session } = record.session
  return withSteps ? { ...session, steps: [...steps] } : session
}

const asRecord = (value: unknown): Record<string, unknown> => (typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {})
const asList = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.map(asRecord) : [])
const blank = (value: unknown) => typeof value !== 'string' || !value.trim()

/** The handles a node must have connected at publish (contract, "Node types"). */
function requiredHandles(node: Schemas['FlowNode']): string[] {
  const config = asRecord(node.config)
  if (NEXT_ONLY.includes(node.type)) return ['next']
  if (node.type === 'send_buttons') return asList(config.buttons).map((button) => `button:${String(button.id)}`)
  if (node.type === 'send_list') return asList(config.rows).map((row) => `row:${String(row.id)}`)
  if (node.type === 'ask_question') return ['answered']
  if (node.type === 'condition') return ['yes', 'no']
  return []
}

/** Shape check for PATCH (ids, types, edges pointing at existing nodes). Returns error messages. */
function graphShapeErrors(graph: FlowGraph | undefined): string[] {
  if (!graph || !Array.isArray(graph.nodes) || !Array.isArray(graph.edges)) return ['A graph needs nodes and edges.']
  const errors: string[] = []
  if (graph.nodes.length > 200) errors.push('A flow can have at most 200 nodes.')
  if (graph.edges.length > 400) errors.push('A flow can have at most 400 edges.')
  const nodeIds = new Set<string>()
  for (const node of graph.nodes) {
    if (!GRAPH_ID.test(node.id)) errors.push(`Node id “${node.id}” isn't valid.`)
    if (nodeIds.has(node.id)) errors.push(`Node id “${node.id}” is used twice.`)
    nodeIds.add(node.id)
    if (!NODE_TYPES.includes(node.type)) errors.push(`Unknown node type “${node.type}”.`)
  }
  const edgeIds = new Set<string>()
  for (const edge of graph.edges) {
    if (!GRAPH_ID.test(edge.id) || edgeIds.has(edge.id)) errors.push(`Edge id “${edge.id}” isn't valid or is used twice.`)
    edgeIds.add(edge.id)
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) errors.push(`Edge “${edge.id}” points at a missing node.`)
  }
  return errors
}

/** A simple version of the publish checks: the start node, required handles, button and row titles. */
function validateGraph(graph: FlowGraph): FlowIssue[] {
  const issues: FlowIssue[] = []
  const issue = (severity: FlowIssue['severity'], code: string, message: string, node_id: string | null = null, field: string | null = null) =>
    issues.push({ severity, code, message, node_id, field })

  for (const message of graphShapeErrors(graph)) issue('error', 'invalid_graph', message)
  const starts = graph.nodes.filter((node) => node.type === 'start')
  if (starts.length !== 1) issue('error', 'start_count', starts.length ? 'A flow can have only one start.' : 'Add a start node.')

  const connected = new Set(graph.edges.map((edge) => `${edge.source}|${edge.source_handle}`))
  for (const node of graph.nodes) {
    const config = asRecord(node.config)
    if (node.type === 'start' && config.trigger === 'keyword' && !(Array.isArray(config.keywords) && config.keywords.length)) {
      issue('error', 'invalid_config', 'Add at least one keyword.', node.id, 'keywords')
    }
    if (['send_buttons', 'send_list', 'ask_question', 'opt_in_request'].includes(node.type) && blank(config.text)) {
      issue('error', 'invalid_config', 'Enter the message text.', node.id, 'text')
    }
    if (node.type === 'send_message' && blank(config.text) && blank(config.media_id)) {
      issue('error', 'invalid_config', 'Enter the message text or attach a file.', node.id, 'text')
    }
    if (node.type === 'send_buttons') {
      const buttons = asList(config.buttons)
      if (buttons.length === 0 || buttons.length > 3) issue('error', 'invalid_config', 'Add 1 to 3 buttons.', node.id, 'buttons')
      buttons.forEach((button, index) => {
        if (blank(button.title)) issue('error', 'invalid_config', `Button ${index + 1} needs a title.`, node.id, `buttons.${index}.title`)
      })
    }
    if (node.type === 'send_list') {
      const rows = asList(config.rows)
      if (rows.length === 0 || rows.length > 10) issue('error', 'invalid_config', 'Add 1 to 10 rows.', node.id, 'rows')
      rows.forEach((row, index) => {
        if (blank(row.title)) issue('error', 'invalid_config', `Row ${index + 1} needs a title.`, node.id, `rows.${index}.title`)
      })
    }
    for (const handle of requiredHandles(node)) {
      if (!connected.has(`${node.id}|${handle}`)) issue('error', 'handle_unconnected', `Connect the “${handle}” output.`, node.id, handle)
    }
    if (['send_buttons', 'send_list'].includes(node.type) && !connected.has(`${node.id}|other`)) {
      issue('warning', 'optional_unconnected', 'Typed replies that match no option end the flow after two reminders.', node.id, 'other')
    }
  }
  return issues
}

const isFlowError = (issues: FlowIssue[]) => issues.some((item) => item.severity === 'error')

function flowFeatureGate(ctx: WorkspaceContext) {
  return mockHasFeature(ctx.workspace.id, 'chatbot_flows')
    ? null
    : errorResponse(409, 'feature_not_available', 'Chatbot flows are not included in your plan.', { feature: 'chatbot_flows' })
}

function validateFlowBody(ctx: WorkspaceContext, body: FlowBody, partial: boolean): Record<string, unknown> {
  const errors: Record<string, unknown> = {}
  if (!partial || body.name !== undefined) {
    const name = body.name?.trim() ?? ''
    if (!name) errors.name = ['This field may not be blank.']
    else if (name.length > 120) errors.name = ['Ensure this field has no more than 120 characters.']
  }
  if (body.phone_number_id && !isWorkspaceNumber(ctx, body.phone_number_id)) errors.phone_number_id = ['Choose a number connected to this workspace.']
  if (body.session_timeout_minutes !== undefined && (body.session_timeout_minutes < 5 || body.session_timeout_minutes > 10080)) {
    errors.session_timeout_minutes = ['Use 5 to 10080 minutes.']
  }
  if (body.draft_graph !== undefined) {
    const shape = graphShapeErrors(body.draft_graph as FlowGraph)
    if (shape.length) errors.draft_graph = shape
  }
  return errors
}

function sameGraph(a: FlowGraph, b: FlowGraph | undefined) {
  return b !== undefined && JSON.stringify(a) === JSON.stringify(b)
}

function endLiveSessions(flowId: string, status: Schemas['FlowSessionStatusEnum']) {
  const now = nowIso()
  for (const { session } of automationState().sessions) {
    if (session.flow.id !== flowId || !LIVE_FLOW_SESSION.includes(session.status)) continue
    session.status = status
    session.ended_at = now
    session.updated_at = now
    session.wait_until = null
    session.expires_at = null
  }
}

const WAITING_REPLY: readonly string[] = ['ask_question', 'send_buttons', 'send_list', 'opt_in_request']

/** Runs a published graph from start until a node waits or the session ends, for `test/`. */
function runUntilWait(graph: FlowGraph, startDetail: string) {
  const byId = new Map(graph.nodes.map((node) => [node.id, node]))
  const steps: Array<{ node: Schemas['FlowNode']; status: Schemas['FlowStepStatusEnum']; detail: string }> = []
  let node = graph.nodes.find((candidate) => candidate.type === 'start')
  let status: Schemas['FlowSessionStatusEnum'] = 'completed'
  for (let count = 0; node && count < 30; count += 1) {
    const config = asRecord(node.config)
    if (WAITING_REPLY.includes(node.type)) {
      steps.push({ node, status: 'waiting', detail: `Sent “${String(config.text ?? '')}”. Waiting for the reply.` })
      status = 'waiting_reply'
      break
    }
    if (node.type === 'wait') {
      steps.push({ node, status: 'waiting', detail: `Waiting ${String(config.amount)} ${String(config.unit)}.` })
      status = 'waiting_timer'
      break
    }
    if (node.type === 'handover') {
      steps.push({ node, status: 'succeeded', detail: 'Handed the conversation to the team.' })
      status = 'handed_over'
      break
    }
    steps.push({ node, status: 'succeeded', detail: node.type === 'start' ? startDetail : node.type === 'end' ? 'Flow finished.' : 'Done.' })
    const current: string = node.id
    const edge = graph.edges.find((candidate) => candidate.source === current && ['next', 'yes'].includes(candidate.source_handle))
    node = edge ? byId.get(edge.target) : undefined
  }
  return { steps, status, current: steps.at(-1)?.node.id ?? 'start' }
}

const flowHandlers: AreaMockHandlers = [
  http.get('/api/v1/automations/flows/', ({ request, query, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const status = query.get('status')
    const items = automationState()
      .flows.filter(({ workspaceId, flow }) => workspaceId === ctx.workspace.id && (!status || flow.status === status))
      .map(presentFlow)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
    return response(200).json(paginate(request, items))
  }),

  http.post('/api/v1/automations/flows/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as FlowBody
    const errors = validateFlowBody(ctx, body, false)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const now = nowIso()
    const record: FlowRecord = {
      workspaceId: ctx.workspace.id,
      versions: [],
      flow: {
        id: crypto.randomUUID(),
        name: body.name?.trim() ?? '',
        status: 'draft',
        phone_number_id: body.phone_number_id ?? null,
        draft_graph: body.draft_graph ? (structuredClone(body.draft_graph) as FlowGraph) : defaultFlowGraph(),
        priority: body.priority ?? 0,
        session_timeout_minutes: body.session_timeout_minutes ?? 1440,
        published_version: null,
        has_unpublished_changes: true,
        trigger: null,
        keywords: [],
        keyword_match: 'exact',
        run_count: 0,
        live_sessions: 0,
        last_triggered_at: null,
        created_at: now,
        updated_at: now,
      },
    }
    automationState().flows.push(record)
    return response(201).json(presentFlow(record))
  }),

  http.get('/api/v1/automations/flows/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    return record ? response(200).json(presentFlow(record)) : response.untyped(notFound())
  }),

  http.patch('/api/v1/automations/flows/{id}/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const body = (await request.json()) as FlowBody
    const errors = validateFlowBody(ctx, body, true)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const { flow } = record
    if (body.name !== undefined) flow.name = body.name.trim()
    if (body.phone_number_id !== undefined) flow.phone_number_id = body.phone_number_id
    if (body.priority !== undefined) flow.priority = body.priority
    if (body.session_timeout_minutes !== undefined) flow.session_timeout_minutes = body.session_timeout_minutes
    if (body.draft_graph !== undefined) {
      flow.draft_graph = structuredClone(body.draft_graph) as FlowGraph
      flow.has_unpublished_changes = !sameGraph(flow.draft_graph, record.versions.at(-1)?.graph)
    }
    flow.updated_at = nowIso()
    return response(200).json(presentFlow(record))
  }),

  http.delete('/api/v1/automations/flows/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const state = automationState()
    const index = state.flows.findIndex((record) => record.workspaceId === ctx.workspace.id && record.flow.id === params.id)
    if (index < 0) return response.untyped(notFound())
    endLiveSessions(params.id, 'expired')
    state.flows.splice(index, 1)
    state.sessions = state.sessions.filter(({ session }) => session.flow.id !== params.id)
    return response(204).empty()
  }),

  http.post('/api/v1/automations/flows/{id}/validate/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const issues = validateGraph(record.flow.draft_graph)
    return response(200).json({ valid: !isFlowError(issues), issues })
  }),

  http.post('/api/v1/automations/flows/{id}/publish/', async ({ request, params, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const issues = validateGraph(record.flow.draft_graph)
    if (isFlowError(issues)) return response.untyped(errorResponse(400, 'flow_invalid', 'Fix the errors in this flow before publishing.', { issues }))
    const gate = flowFeatureGate(ctx)
    if (gate) return response.untyped(gate)

    const user = db.users.find((candidate) => candidate.id === ctx.user.id)
    const now = nowIso()
    const version: Schemas['FlowVersion'] = {
      id: crypto.randomUUID(),
      number: (record.versions.at(-1)?.version.number ?? 0) + 1,
      published_at: now,
      published_by: user ? { id: user.id, full_name: user.full_name ?? '', email: user.email } : null,
    }
    record.versions.push({ version, graph: structuredClone(record.flow.draft_graph) })
    const start = asRecord(record.flow.draft_graph.nodes.find((node) => node.type === 'start')?.config)
    const { flow } = record
    flow.status = 'active'
    flow.published_version = { id: version.id, number: version.number, published_at: now }
    flow.has_unpublished_changes = false
    flow.trigger = (start.trigger as Schemas['FlowTriggerEnum'] | undefined) ?? 'manual'
    flow.keywords = flow.trigger === 'keyword' && Array.isArray(start.keywords) ? start.keywords.map(String) : []
    flow.keyword_match = start.keyword_match === 'contains' ? 'contains' : 'exact'
    flow.updated_at = now
    return response(200).json(presentFlow(record))
  }),

  http.post('/api/v1/automations/flows/{id}/pause/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    if (!record.flow.published_version) return response.untyped(errorResponse(409, 'flow_not_published', 'Publish the flow first.'))
    record.flow.status = 'paused'
    record.flow.updated_at = nowIso()
    endLiveSessions(record.flow.id, 'expired')
    return response(200).json(presentFlow(record))
  }),

  http.post('/api/v1/automations/flows/{id}/activate/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    if (!record.flow.published_version) return response.untyped(errorResponse(409, 'flow_not_published', 'Publish the flow first.'))
    const gate = flowFeatureGate(ctx)
    if (gate) return response.untyped(gate)
    record.flow.status = 'active'
    record.flow.updated_at = nowIso()
    return response(200).json(presentFlow(record))
  }),

  http.get('/api/v1/automations/flows/{id}/versions/', ({ request, params, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const items = record.versions.map(({ version }) => version).sort((a, b) => b.number - a.number)
    return response(200).json(paginate(request, items))
  }),

  http.post('/api/v1/automations/flows/{id}/restore/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const body = (await request.json()) as Partial<Schemas['FlowRestoreRequest']>
    const version = record.versions.find((item) => item.version.id === body.version_id)
    if (!version) return response.untyped(validationError({ version_id: ['Choose a version of this flow.'] }))
    record.flow.draft_graph = structuredClone(version.graph)
    record.flow.has_unpublished_changes = !sameGraph(record.flow.draft_graph, record.versions.at(-1)?.graph)
    record.flow.updated_at = nowIso()
    return response(200).json(presentFlow(record))
  }),

  http.post('/api/v1/automations/flows/{id}/test/', async ({ request, params, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findFlow(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const body = (await request.json()) as Partial<Schemas['FlowTestRequest']>
    const version = record.versions.at(-1)
    if (record.flow.status !== 'active' || !version) {
      return response.untyped(errorResponse(409, 'flow_not_active', 'Publish and activate the flow to test it.'))
    }
    const contactIndex = /^e0f1a2b3-c4d5-4e6f-8a9b-(\d{12})$/.exec(body.contact_id ?? '')
    const conversationId = body.contact_id ? flowConversationFor(body.contact_id) : null
    if (!contactIndex || !conversationId) {
      return response.untyped(errorResponse(409, 'no_conversation', 'This contact has no conversation yet. Ask them to message you first.'))
    }

    const state = automationState()
    const now = nowIso()
    for (const { session } of state.sessions) {
      if (session.conversation_id === conversationId && LIVE_FLOW_SESSION.includes(session.status)) {
        session.status = 'replaced'
        session.ended_at = now
        session.updated_at = now
      }
    }
    const user = db.users.find((candidate) => candidate.id === ctx.user.id)
    const run = runUntilWait(version.graph, `Started as a test by ${user?.full_name || 'a team member'}.`)
    const live = LIVE_FLOW_SESSION.includes(run.status)
    const id = crypto.randomUUID()
    state.sessions.push({
      workspaceId: ctx.workspace.id,
      session: {
        id,
        flow: { id: record.flow.id, name: record.flow.name },
        version_number: version.version.number,
        contact: flowContact(Number(contactIndex[1]) - 1),
        conversation_id: conversationId,
        status: run.status,
        source: 'test',
        current_node_id: run.current,
        variables: {},
        wait_until: null,
        expires_at: live ? new Date(Date.now() + record.flow.session_timeout_minutes * 60_000).toISOString() : null,
        ended_at: live ? null : now,
        created_at: now,
        updated_at: now,
        steps: run.steps.map((step) => ({
          id: crypto.randomUUID(),
          node_id: step.node.id,
          node_type: step.node.type,
          status: step.status,
          detail: step.detail,
          message_id: null,
          created_at: now,
        })),
      },
    })
    record.flow.run_count += 1
    record.flow.last_triggered_at = now
    return response(202).json({ session_id: id })
  }),

  http.get('/api/v1/automations/flow-sessions/', ({ request, query, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const flow = query.get('flow')
    const status = query.get('status')
    const contact = query.get('contact')
    const items = automationState()
      .sessions.filter(
        ({ workspaceId, session }) =>
          workspaceId === ctx.workspace.id &&
          (!flow || session.flow.id === flow) &&
          (!status || session.status === status) &&
          (!contact || session.contact.id === contact),
      )
      .map((record) => presentSession(record, false))
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
    return response(200).json(paginate(request, items))
  }),

  http.get('/api/v1/automations/flow-sessions/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findSession(ctx.workspace.id, params.id)
    return record ? response(200).json(presentSession(record, true)) : response.untyped(notFound())
  }),

  http.post('/api/v1/automations/flow-sessions/{id}/end/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findSession(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const { session } = record
    if (LIVE_FLOW_SESSION.includes(session.status)) {
      const now = nowIso()
      session.status = 'completed'
      session.ended_at = now
      session.updated_at = now
      session.wait_until = null
      session.expires_at = null
    }
    return response(200).json(presentSession(record, true))
  }),
]

/** Keyword rules need the plan's `keyword_automations` (Kaveri's retired Starter plan lacks it). */
function featureGate(ctx: WorkspaceContext, trigger: string | undefined) {
  if (trigger !== 'keyword' || mockHasFeature(ctx.workspace.id, 'keyword_automations')) return null
  return errorResponse(403, 'feature_not_available', 'Keyword automations are not included in your plan.', { feature: 'keyword_automations' })
}

function applyRule(rule: MockRule, body: RuleBody) {
  if (body.name !== undefined) rule.name = body.name.trim()
  if (body.is_active !== undefined) rule.is_active = body.is_active
  if (body.trigger !== undefined) rule.trigger = body.trigger
  if (body.keywords !== undefined) rule.keywords = body.keywords.map((keyword) => keyword.trim()).filter(Boolean)
  if (body.keyword_match !== undefined) rule.keyword_match = body.keyword_match
  if (body.phone_number_id !== undefined) rule.phone_number_id = body.phone_number_id
  if (body.actions !== undefined) rule.actions = body.actions.map((action) => ({ type: action.type, config: action.config ?? {} }))
  if (body.cooldown_minutes !== undefined) rule.cooldown_minutes = body.cooldown_minutes
  if (body.priority !== undefined) rule.priority = body.priority
  if (body.stop_processing !== undefined) rule.stop_processing = body.stop_processing
  rule.updated_at = nowIso()
}

function findRule(workspaceId: string, id: string) {
  return automationState().rules.find((record) => record.workspaceId === workspaceId && record.rule.id === id)
}

function hoursResponse(workspaceId: string): Schemas['BusinessHours'] {
  const hours = hoursFor(workspaceId)
  return { enabled: hours.enabled, time_zone: workspaceTimeZone(workspaceId), schedule: hours.schedule.map((slot) => ({ ...slot })) }
}

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/automations/rules/', ({ request, query, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const trigger = query.get('trigger')
    const active = query.get('is_active')
    const items = automationState()
      .rules.filter(
        ({ workspaceId, rule }) =>
          workspaceId === ctx.workspace.id && (!trigger || rule.trigger === trigger) && (active === null || String(rule.is_active) === active),
      )
      .map(({ rule }) => ({ ...rule }))
      .sort((a, b) => a.priority - b.priority || a.created_at.localeCompare(b.created_at))
    return response(200).json(paginate(request, items))
  }),

  http.post('/api/v1/automations/rules/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as RuleBody
    const errors = validateRule(ctx, body)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const gate = featureGate(ctx, body.trigger)
    if (gate) return response.untyped(gate)

    const now = nowIso()
    const rule: MockRule = {
      id: crypto.randomUUID(),
      name: '',
      is_active: true,
      trigger: 'keyword',
      keywords: [],
      keyword_match: 'exact',
      phone_number_id: null,
      actions: [],
      cooldown_minutes: 0,
      priority: 0,
      stop_processing: false,
      run_count: 0,
      last_triggered_at: null,
      created_at: now,
      updated_at: now,
    }
    applyRule(rule, body)
    automationState().rules.push({ workspaceId: ctx.workspace.id, rule })
    return response(201).json({ ...rule })
  }),

  http.get('/api/v1/automations/rules/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findRule(ctx.workspace.id, params.id)
    return record ? response(200).json({ ...record.rule }) : response.untyped(notFound())
  }),

  http.patch('/api/v1/automations/rules/{id}/', async ({ request, params, response }) => {
    await mockDelay(150)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const record = findRule(ctx.workspace.id, params.id)
    if (!record) return response.untyped(notFound())
    const body = (await request.json()) as RuleBody
    const merged: RuleBody = { ...record.rule, ...body }
    const errors = validateRule(ctx, merged)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const gate = body.trigger !== undefined || body.keywords !== undefined || body.is_active ? featureGate(ctx, merged.trigger) : null
    if (gate) return response.untyped(gate)
    applyRule(record.rule, body)
    return response(200).json({ ...record.rule })
  }),

  http.delete('/api/v1/automations/rules/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const { rules } = automationState()
    const index = rules.findIndex((record) => record.workspaceId === ctx.workspace.id && record.rule.id === params.id)
    if (index < 0) return response.untyped(notFound())
    rules.splice(index, 1)
    return response(204).empty()
  }),

  http.get('/api/v1/automations/business-hours/', ({ request, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    return response(200).json(hoursResponse(ctx.workspace.id))
  }),

  http.patch('/api/v1/automations/business-hours/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as Partial<Schemas['PatchedBusinessHoursRequest']>
    const hours = hoursFor(ctx.workspace.id)

    if (body.schedule !== undefined) {
      if (body.schedule.length > 50) return response.untyped(validationError({ schedule: ['Use at most 50 time slots.'] }))
      const slotErrors = body.schedule.map((slot) => {
        const error: Record<string, string[]> = {}
        if (!Number.isInteger(slot.day) || slot.day < 0 || slot.day > 6) error.day = ['Day must be 0 (Monday) to 6 (Sunday).']
        if (!TIME.test(slot.start)) error.start = ['Use HH:MM.']
        if (!TIME.test(slot.end)) error.end = ['Use HH:MM.']
        else if (slot.start === slot.end) error.end = ['Start and end must differ.']
        return error
      })
      if (slotErrors.some((error) => Object.keys(error).length > 0)) return response.untyped(validationError({ schedule: slotErrors }))
      hours.schedule = body.schedule.map(({ day, start, end }) => ({ day, start, end }))
    }
    if (body.enabled !== undefined) hours.enabled = body.enabled
    return response(200).json(hoursResponse(ctx.workspace.id))
  }),

  http.get('/api/v1/automations/runs/', ({ request, query, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const rule = query.get('rule')
    const status = query.get('status')
    const items = automationState()
      .runs.filter(({ workspaceId, run }) => workspaceId === ctx.workspace.id && (!rule || run.rule.id === rule) && (!status || run.status === status))
      .map(({ run }) => run)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
    return response(200).json(paginate(request, items))
  }),

  ...flowHandlers,
]
