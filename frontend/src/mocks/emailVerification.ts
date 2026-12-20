/**
 * Mock of the backend rule that connecting a number, launching or resuming a campaign and inviting
 * teammates need a confirmed email.
 *
 * The seeded users are confirmed, so nothing is blocked by default. To see the blocked state in mock
 * mode, register a new account, or make the demo user unconfirmed (it has campaigns and a team):
 *
 *     localStorage.setItem('upchatz.mock-only.unconfirmed-email', '1') // then reload
 *
 * "Resend email" prints the confirmation link to the console. Opening it clears the key, which every
 * tab reads, so the other tabs recover like they do with the real API. Tests set
 * `user.email_verified_at = null`, and `db.emailVerificationRule = false` to turn the rule off.
 */

import { db, type MockUser } from './db'
import { ids } from './seed'
import { errorResponse, nowIso, type MockErrorResponse } from './utils'

export const MOCK_UNCONFIRMED_KEY = 'upchatz.mock-only.unconfirmed-email'

function demoUserUnconfirmed(): boolean {
  try {
    return typeof window !== 'undefined' && window.localStorage.getItem(MOCK_UNCONFIRMED_KEY) === '1'
  } catch {
    return false
  }
}

/** The mock database whose demo user the key made unconfirmed. */
let switchedIn: object | null = null

/** Follows the localStorage switch, which another tab may have cleared by confirming the email. */
function syncDemoUser(user: MockUser) {
  if (user.id !== ids.demoUser) return
  if (demoUserUnconfirmed()) {
    user.email_verified_at = null
    switchedIn = db.generation
  } else if (switchedIn === db.generation) {
    user.email_verified_at ??= nowIso()
    switchedIn = null
  }
}

/** `email_verification_required` of the user object. */
export function emailVerificationRequired(user: MockUser): boolean {
  syncDemoUser(user)
  return db.emailVerificationRule && !user.email_verified_at
}

/** The 403 for a blocked action, or null when it may go on. Check the role first, like the backend. */
export function emailNotVerified(user: MockUser): MockErrorResponse | null {
  if (!emailVerificationRequired(user)) return null
  return errorResponse(403, 'email_not_verified', 'Confirm your email address first.')
}

export function markEmailVerified(user: MockUser) {
  user.email_verified_at ??= nowIso()
  if (user.id !== ids.demoUser) return
  try {
    window.localStorage.removeItem(MOCK_UNCONFIRMED_KEY)
  } catch {
    // ignore
  }
}
