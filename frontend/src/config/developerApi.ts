/**
 * The public developer API as the website, the dashboard and the help guide show it
 * (docs/contracts/developer-api.md). The sample body is typed against the generated schema, so a
 * renamed or removed field fails the type check, and `src/config/developerApi.test.ts` checks the
 * path and the field names against backend/openapi.yml.
 */
import type { components } from '../api/schema'
import { site } from './site'

export const DEVELOPER_API_PATH = '/api/v1/developer/messages/'
export const DEVELOPER_API_URL = `https://app.${site.domain}${DEVELOPER_API_PATH}`
/** The environment variable the examples read the key from: never a key in the code. */
export const API_KEY_VARIABLE = 'UPCHATZ_API_KEY'

type MessageRequest = components['schemas']['DeveloperMessageRequestRequest']

/** An example request with an obviously fake number. */
export const sampleMessageRequest = {
  phone: '+919876543210',
  name: 'Asha Rao',
  template: 'welcome',
  language: 'en',
  values: ['Asha'],
  whatsapp_permission: true,
  reference: 'signup-10045',
} satisfies MessageRequest

/** The `curl` example: the key comes from an environment variable. */
export function sampleCurl(): string {
  const body = JSON.stringify(sampleMessageRequest, null, 2)
    .split('\n')
    .map((line, index) => (index === 0 ? line : `  ${line}`))
    .join('\n')
  return `curl ${DEVELOPER_API_URL} \\
  -H "Authorization: Bearer $${API_KEY_VARIABLE}" \\
  -H "Content-Type: application/json" \\
  -d '${body}'`
}

type MessageAccepted = components['schemas']['DeveloperMessageAccepted']

/** What an accepted request answers (202): queued, not delivered. */
export const sampleAccepted = {
  id: '4b0f3c2e-8a51-4c7d-9e2f-1a6b3c5d7e90',
  reference: sampleMessageRequest.reference,
  status: 'accepted',
  message_id: '9d2e4f6a-1b3c-4d5e-8f7a-0b1c2d3e4f5a',
  message_status: 'queued',
  phone: sampleMessageRequest.phone,
  template: { name: sampleMessageRequest.template, language: sampleMessageRequest.language, category: 'UTILITY' },
  created_at: '2027-01-01T10:15:00Z',
  replayed: false,
} satisfies MessageAccepted
