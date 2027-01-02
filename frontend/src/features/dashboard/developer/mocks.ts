/** Mock handlers for `/api/v1/developer/` (docs/contracts/developer-api.md), owner and admin only like the API. */
import { HttpResponse } from 'msw'
import { authorize, errorResponse, http, mockDelay, notFound, nowIso, paginate, uuid, validationError } from '../../../mocks/utils'
import type { AreaMockHandlers } from '../registry/types'
import { developerState, type MockApiKey } from './mockState'
import type { ApiKey } from './types'

const MAX_ACTIVE_KEYS = 10
const DEFAULT_DAILY_LIMIT = 1000
const MAX_DAILY_LIMIT = 10000
const DAY_MS = 86_400_000

function toKey({ workspaceId: _workspace, createdById: _creator, ...key }: MockApiKey): ApiKey {
  return key
}

/** An obviously fake key: the mock never makes a real one. */
function fakeSecret(): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
  const bytes = crypto.getRandomValues(new Uint8Array(43))
  return `upc_live_${Array.from(bytes, (byte) => alphabet[byte % alphabet.length]).join('')}`
}

function acceptedLast24h(workspaceId: string) {
  const since = Date.now() - DAY_MS
  return developerState().requests.filter(
    (row) => row.workspaceId === workspaceId && row.outcome === 'accepted' && Date.parse(row.created_at) > since,
  ).length
}

function settingsBody(workspaceId: string) {
  return {
    daily_limit: developerState().settings.get(workspaceId) ?? DEFAULT_DAILY_LIMIT,
    daily_limit_default: DEFAULT_DAILY_LIMIT,
    daily_limit_max: MAX_DAILY_LIMIT,
    accepted_last_24h: acceptedLast24h(workspaceId),
  }
}

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/developer/keys/', ({ request, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const keys = developerState()
      .keys.filter((key) => key.workspaceId === ctx.workspace.id)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map(toKey)
    return response(200).json(keys)
  }),

  http.post('/api/v1/developer/keys/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as { name?: string }
    const name = (body.name ?? '').trim()
    if (!name) return response.untyped(validationError({ name: ['Give the key a name.'] }))
    if (name.length > 80) return response.untyped(validationError({ name: ['Ensure this field has no more than 80 characters.'] }))
    const state = developerState()
    const active = state.keys.filter((key) => key.workspaceId === ctx.workspace.id && key.status === 'active')
    if (active.length >= MAX_ACTIVE_KEYS) {
      return response.untyped(
        errorResponse(409, 'api_key_limit', `A workspace can have ${MAX_ACTIVE_KEYS} active API keys. Cancel one you no longer use first.`),
      )
    }
    const secret = fakeSecret()
    const key: MockApiKey = {
      id: uuid(),
      workspaceId: ctx.workspace.id,
      createdById: ctx.user.id,
      name,
      prefix: secret.slice(0, 'upc_live_'.length + 8),
      status: 'active',
      created_at: nowIso(),
      created_by_name: ctx.user.full_name ?? '',
      created_by_is_member: true,
      created_by_is_admin: true,
      last_used_at: null,
      last_used_ip: '',
      cancelled_at: null,
      cancelled_by_name: '',
    }
    state.keys.unshift(key)
    return response(201).json({ ...toKey(key), key: secret })
  }),

  http.post('/api/v1/developer/keys/{id}/cancel/', async ({ request, params, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const key = developerState().keys.find((candidate) => candidate.id === params.id && candidate.workspaceId === ctx.workspace.id)
    if (!key) return response.untyped(notFound())
    if (key.status === 'active') {
      key.status = 'cancelled'
      key.cancelled_at = nowIso()
      key.cancelled_by_name = ctx.user.full_name ?? ''
    }
    return response(200).json(toKey(key))
  }),

  http.get('/api/v1/developer/requests/', ({ request, query, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const outcome = query.get('outcome')
    // Like the backend: `unknown` finds rows whose address couldn't be confirmed (stored as '').
    const ipQuery = query.get('ip')?.trim().toLowerCase()
    const ip = ipQuery === 'unknown' ? '' : ipQuery
    const reference = query.get('reference')
    const key = query.get('key')
    const rows = developerState()
      .requests.filter(
        (row) =>
          row.workspaceId === ctx.workspace.id &&
          (!outcome || row.outcome === outcome) &&
          (!ipQuery || row.ip.toLowerCase() === ip) &&
          (!reference || row.reference === reference) &&
          (!key || row.api_key_id === key),
      )
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map(({ workspaceId: _workspace, ...row }) => row)
    return response(200).json(paginate(request, rows))
  }),

  http.get('/api/v1/developer/settings/', ({ request, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    return response(200).json(settingsBody(ctx.workspace.id))
  }),

  http.patch('/api/v1/developer/settings/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as { daily_limit?: unknown }
    const limit = body.daily_limit
    if (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1 || limit > MAX_DAILY_LIMIT) {
      return response.untyped(validationError({ daily_limit: [`Ensure this value is between 1 and ${MAX_DAILY_LIMIT}.`] }))
    }
    developerState().settings.set(ctx.workspace.id, limit)
    return response(200).json(settingsBody(ctx.workspace.id))
  }),

  // The public endpoint takes an API key, never a dashboard session: the mock answers as the API does
  // to a browser (the dashboard never calls it).
  http.post('/api/v1/developer/messages/', ({ response }) =>
    response.untyped(
      HttpResponse.json(
        {
          error: {
            code: 'invalid_api_key',
            message: "The API key is missing, wrong or cancelled. Send it as 'Authorization: Bearer <key>'.",
            details: { request_id: uuid() },
          },
        },
        { status: 401 },
      ),
    ),
  ),
]
