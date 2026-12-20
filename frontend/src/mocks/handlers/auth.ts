import { HttpResponse } from 'msw'
import type { Me, Schemas } from '../../api/types'
import { db, type MockUser } from '../db'
import { emailVerificationRequired, markEmailVerified } from '../emailVerification'
import { endMockSession, readMockSession, rotateMockSession, startMockSession } from '../session'
import { authenticate, errorResponse, http, issueAccessToken, mockDelay, nowIso, uuid, validationError } from '../utils'

function publicUser(user: MockUser): Schemas['User'] {
  return {
    id: user.id,
    email: user.email,
    full_name: user.full_name,
    date_joined: user.date_joined,
    email_verification_required: emailVerificationRequired(user),
    email_verified_at: user.email_verified_at,
  }
}

export function meFor(user: MockUser): Me {
  return {
    ...publicUser(user),
    memberships: db.memberships
      .filter((membership) => membership.user_id === user.id)
      .flatMap((membership) => {
        const workspace = db.workspaces.find((candidate) => candidate.id === membership.workspace_id)
        return workspace
          ? [
              {
                workspace_id: workspace.id,
                workspace_name: workspace.name,
                workspace_slug: workspace.slug,
                role: membership.role,
              },
            ]
          : []
      }),
  }
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

/**
 * Mock email-link tokens: `mock-verify-<userId>` confirms an email and `mock-reset-<userId>` resets
 * a password. Anything else is "invalid or expired", like a real used or old link.
 */
export const VERIFY_TOKEN_PREFIX = 'mock-verify-'
export const RESET_TOKEN_PREFIX = 'mock-reset-'
const INVALID_LINK = 'This link is invalid or has expired.'

function userFromToken(token: unknown, prefix: string): MockUser | undefined {
  if (typeof token !== 'string' || !token.startsWith(prefix)) return undefined
  const userId = token.slice(prefix.length)
  return db.users.find((user) => user.id === userId)
}

/** The real API requires `X-UpChatz-Auth: 1` on the refresh-cookie endpoints. */
function csrfRejected(request: Request) {
  if (request.headers.get('X-UpChatz-Auth') === '1') return null
  return errorResponse(403, 'auth_header_required', 'The X-UpChatz-Auth header is required.')
}

/*
 * Login and register "set the refresh cookie" (a mock-only session in `mocks/session.ts`) and
 * return only the access token, like the real API. Refresh reads and rotates that session, so a
 * demo session survives page reloads; logout ends it.
 */
export const authHandlers = [
  http.post('/api/v1/auth/token/', async ({ request, response }) => {
    await mockDelay()
    const body = (await request.json()) as Partial<Schemas['TokenObtainPairRequest']>
    const user = db.users.find((candidate) => candidate.email.toLowerCase() === String(body.email ?? '').toLowerCase())
    if (!user || user.password !== body.password) {
      return response.untyped(
        errorResponse(401, 'no_active_account', 'No active account found with the given credentials'),
      )
    }
    startMockSession(user.id)
    return response(200).json({ access: issueAccessToken(user.id) })
  }),

  http.post('/api/v1/auth/token/refresh/', ({ request, response }) => {
    const rejected = csrfRejected(request)
    if (rejected) {
      endMockSession()
      return response.untyped(rejected)
    }
    const session = rotateMockSession()
    if (!session) return response.untyped(errorResponse(401, 'not_authenticated', 'No refresh session.'))
    return response(200).json({ access: issueAccessToken(session.userId) })
  }),

  http.post('/api/v1/auth/register/', async ({ request, response }) => {
    await mockDelay()
    const body = (await request.json()) as Partial<Schemas['RegisterRequest']>
    const email = String(body.email ?? '').trim()
    const errors: Record<string, string[]> = {}
    if (!EMAIL_RE.test(email)) errors.email = ['Enter a valid email address.']
    else if (db.users.some((user) => user.email.toLowerCase() === email.toLowerCase())) {
      errors.email = ['A user with that email already exists.']
    }
    if (String(body.password ?? '').length < 8) {
      errors.password = ['This password is too short. It must contain at least 8 characters.']
    }
    if (Object.keys(errors).length) return response.untyped(validationError(errors))

    const user: MockUser = {
      id: uuid(),
      email,
      full_name: String(body.full_name ?? ''),
      date_joined: nowIso(),
      email_verified_at: null,
      password: String(body.password),
    }
    db.users.push(user)
    startMockSession(user.id)
    return response(201).json({ user: publicUser(user), access: issueAccessToken(user.id) })
  }),

  http.post('/api/v1/auth/logout/', ({ request, response }) => {
    const rejected = csrfRejected(request)
    if (rejected) return response.untyped(rejected)
    endMockSession()
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.get('/api/v1/auth/me/', ({ request, response }) => {
    const user = authenticate(request)
    if (user instanceof Response) return response.untyped(user)
    return response(200).json(meFor(user))
  }),

  http.patch('/api/v1/auth/me/', async ({ request, response }) => {
    const user = authenticate(request)
    if (user instanceof Response) return response.untyped(user)
    const body = (await request.json()) as Schemas['PatchedMeRequest']
    if (typeof body.full_name === 'string') user.full_name = body.full_name
    return response(200).json(meFor(user))
  }),

  http.post('/api/v1/auth/password/change/', async ({ request, response }) => {
    const user = authenticate(request)
    if (user instanceof Response) return response.untyped(user)
    const body = (await request.json()) as Partial<Schemas['PasswordChangeRequest']>
    if (body.current_password !== user.password) {
      return response.untyped(validationError({ current_password: ['Your current password is incorrect.'] }))
    }
    user.password = String(body.new_password ?? '')
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.post('/api/v1/auth/email/verify/request/', ({ request, response }) => {
    const user = authenticate(request)
    if (user instanceof Response) return response.untyped(user)
    // No email is sent in mock mode; this is the link it would hold.
    if (import.meta.env.MODE !== 'test') console.info(`[mock] Confirm the email: /app/verify-email?token=${VERIFY_TOKEN_PREFIX}${user.id}`)
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.post('/api/v1/auth/email/verify/', async ({ request, response }) => {
    await mockDelay()
    const body = (await request.json()) as { token?: unknown }
    const user = userFromToken(body.token, VERIFY_TOKEN_PREFIX)
    if (!user) return response.untyped(validationError({ token: [INVALID_LINK] }))
    markEmailVerified(user)
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.post('/api/v1/auth/password/reset/', async ({ response }) => {
    await mockDelay()
    // Always 204 so the response never reveals whether an account exists.
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.post('/api/v1/auth/password/reset/confirm/', async ({ request, response }) => {
    await mockDelay()
    const body = (await request.json()) as { token?: unknown; new_password?: unknown }
    const user = userFromToken(body.token, RESET_TOKEN_PREFIX)
    if (!user) return response.untyped(validationError({ token: [INVALID_LINK] }))
    const password = String(body.new_password ?? '')
    if (password.length < 8) {
      return response.untyped(
        validationError({ new_password: ['This password is too short. It must contain at least 8 characters.'] }),
      )
    }
    user.password = password
    // The reset link reached the inbox, which confirms the address too.
    markEmailVerified(user)
    // The real API signs the user out everywhere.
    if (readMockSession()?.userId === user.id) endMockSession()
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),
]
