/**
 * In-memory API keys, request log and settings for mock mode and tests, rebuilt whenever the shared
 * mock database is reset. IPs come only from the documentation ranges (203.0.113.x, 198.51.100.x,
 * 192.0.2.x, 2001:db8::/32); keys and phone numbers are obviously fake.
 */
import { db, type Mutable } from '../../../mocks/db'
import { ids } from '../../../mocks/seed'
import type { ApiKey, ApiRequestRow } from './types'

export type MockApiKey = Mutable<ApiKey> & { workspaceId: string; createdById: string | null }
export type MockApiRequest = ApiRequestRow & { workspaceId: string }

export const keyIds = {
  website: 'a9e10000-0000-4000-8000-000000000001',
  agency: 'a9e10000-0000-4000-8000-000000000002',
  old: 'a9e10000-0000-4000-8000-000000000003',
} as const

/** A user who made a key and has since left the workspace (not a member any more). */
const FORMER_MEMBER = { id: '0b6c2f1e-8a41-4d7e-9c55-1f0a7b3e2dff', name: 'Vikram Joshi' }

function build() {
  const now = Date.now()
  const minutesAgo = (minutes: number) => new Date(now - minutes * 60_000).toISOString()
  const daysAgo = (days: number) => minutesAgo(days * 24 * 60)
  const workspaceId = ids.sharmaSweets

  const keys: MockApiKey[] = [
    {
      id: keyIds.website,
      workspaceId,
      createdById: ids.demoUser,
      name: 'Website',
      prefix: 'upc_live_Xk29pQa7',
      status: 'active',
      created_at: daysAgo(21),
      created_by_name: 'Rohan Sharma',
      created_by_is_member: true,
      created_by_is_admin: true,
      last_used_at: minutesAgo(3),
      last_used_ip: '203.0.113.24',
      cancelled_at: null,
      cancelled_by_name: '',
    },
    {
      id: keyIds.agency,
      workspaceId,
      createdById: FORMER_MEMBER.id,
      name: 'Agency test server',
      prefix: 'upc_live_Mb81cTz0',
      status: 'active',
      created_at: daysAgo(40),
      created_by_name: FORMER_MEMBER.name,
      created_by_is_member: false,
      created_by_is_admin: false,
      last_used_at: daysAgo(6),
      last_used_ip: '198.51.100.31',
      cancelled_at: null,
      cancelled_by_name: '',
    },
    {
      id: keyIds.old,
      workspaceId,
      createdById: ids.demoUser,
      name: 'Old website',
      prefix: 'upc_live_Hq04wLn5',
      status: 'cancelled',
      created_at: daysAgo(70),
      created_by_name: 'Rohan Sharma',
      created_by_is_member: true,
      created_by_is_admin: true,
      last_used_at: daysAgo(22),
      last_used_ip: '203.0.113.24',
      cancelled_at: daysAgo(21),
      cancelled_by_name: 'Rohan Sharma',
    },
  ]

  const website = keys[0]
  const agency = keys[1]
  let sequence = 0
  const request = (
    minutes: number,
    fields: Partial<MockApiRequest> & Pick<MockApiRequest, 'outcome' | 'status'>,
    key: MockApiKey = website,
  ): MockApiRequest => {
    sequence += 1
    const id = `a9e20000-0000-4000-8000-${String(sequence).padStart(12, '0')}`
    return {
      id,
      workspaceId,
      request_id: id,
      created_at: minutesAgo(minutes),
      updated_at: minutesAgo(minutes),
      reference: '',
      api_key_id: key.id,
      key_name: key.name,
      key_prefix: key.prefix,
      ip: '203.0.113.24',
      new_ip: false,
      user_agent: 'ExampleShop/2.1 (+server)',
      http_status: 202,
      duration_ms: 84,
      count: 1,
      phone_masked: '',
      template_name: '',
      template_language: '',
      template_category: '',
      error_code: '',
      error_message: '',
      message_id: null,
      ...fields,
    }
  }
  const welcome = { template_name: 'welcome', template_language: 'en', template_category: 'UTILITY' }

  const requests: MockApiRequest[] = [
    request(3, { ...welcome, outcome: 'accepted', status: 'queued', reference: 'signup-10051', phone_masked: '+9198******10', message_id: 'a9e30000-0000-4000-8000-000000000001' }),
    request(18, { ...welcome, outcome: 'accepted', status: 'read', reference: 'signup-10050', phone_masked: '+9191******42', message_id: 'a9e30000-0000-4000-8000-000000000002' }),
    request(19, { ...welcome, outcome: 'replayed', status: 'read', reference: 'signup-10050', phone_masked: '+9191******42', message_id: 'a9e30000-0000-4000-8000-000000000002' }),
    request(47, {
      ...welcome,
      outcome: 'refused',
      status: 'refused',
      reference: 'signup-10049',
      phone_masked: '+9199******07',
      http_status: 409,
      error_code: 'contact_opted_out',
      error_message: 'This contact has opted out of messages from this business.',
    }),
    request(95, {
      ...welcome,
      outcome: 'accepted',
      status: 'failed',
      reference: 'signup-10048',
      phone_masked: '+9197******63',
      message_id: 'a9e30000-0000-4000-8000-000000000003',
      error_code: '131026',
      error_message: 'Message undeliverable',
    }),
    request(
      130,
      {
        outcome: 'refused',
        status: 'refused',
        ip: '192.0.2.77',
        new_ip: true,
        user_agent: 'curl/8.5.0',
        http_status: 401,
        error_code: 'invalid_api_key',
        error_message: 'The key was cancelled.',
        count: 12,
      },
      keys[2],
    ),
    request(
      240,
      {
        template_name: 'offer_week',
        template_language: 'en',
        template_category: 'MARKETING',
        outcome: 'refused',
        status: 'refused',
        reference: 'promo-88',
        phone_masked: '+9198******55',
        ip: '2001:db8::2a',
        new_ip: true,
        http_status: 400,
        error_code: 'marketing_permission_required',
        error_message: 'This is a marketing template. Send it only to people who agreed to offers from you, with marketing_permission: true.',
      },
      agency,
    ),
    request(60 * 26, { ...welcome, outcome: 'accepted', status: 'delivered', reference: 'signup-10047', phone_masked: '+9190******18', message_id: 'a9e30000-0000-4000-8000-000000000004', new_ip: true }),
    // An address that couldn't be confirmed is logged as '' and never marked new.
    request(60 * 30, { ...welcome, outcome: 'accepted', status: 'delivered', reference: 'signup-10046', phone_masked: '+9193******71', message_id: 'a9e30000-0000-4000-8000-000000000005', ip: '' }),
  ]

  return {
    keys,
    requests,
    settings: new Map<string, number>([[workspaceId, 1000]]),
  }
}

let state: ReturnType<typeof build> | null = null
let generation: object | null = null

/** The developer API mock state, rebuilt after every `resetMockDb()`. */
export function developerState() {
  if (state === null || generation !== db.generation) {
    state = build()
    generation = db.generation
  }
  return state
}
