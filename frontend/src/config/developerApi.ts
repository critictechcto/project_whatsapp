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

type SampleField = [name: string, value: unknown]

/** The sample's fields, with the reference taken from the client's own user id in code examples. */
function fields(): SampleField[] {
  return Object.entries(sampleMessageRequest)
}

function bodyLines(render: (name: string, value: unknown) => string, indent: string): string {
  return fields()
    .map(([name, value]) => `${indent}${render(name, value)},`)
    .join('\n')
}

/** Node 18+ (`fetch`), on the server. */
export function sampleNode(): string {
  const body = bodyLines(
    (name, value) => (name === 'reference' ? `${name}: \`signup-\${user.id}\`` : `${name}: ${JSON.stringify(value)}`),
    '    ',
  )
  return `// Node 18 or later, on your server only.
const response = await fetch("${DEVELOPER_API_URL}", {
  method: "POST",
  headers: {
    Authorization: \`Bearer \${process.env.${API_KEY_VARIABLE}}\`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
${body}
  }),
});
const result = await response.json();
if (!response.ok) {
  console.error(response.status, result.error.code, result.error.details?.request_id);
}`
}

/** PHP with cURL, on the server. */
export function samplePhp(): string {
  const body = bodyLines(
    (name, value) => `"${name}" => ${name === 'reference' ? '"signup-" . $user_id' : JSON.stringify(value)}`,
    '    ',
  )
  return `<?php
// On your server only. The key comes from your server's settings, never from the page.
$body = json_encode([
${body}
]);
$ch = curl_init("${DEVELOPER_API_URL}");
curl_setopt_array($ch, [
    CURLOPT_POST => true,
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_HTTPHEADER => [
        "Authorization: Bearer " . getenv("${API_KEY_VARIABLE}"),
        "Content-Type: application/json",
    ],
    CURLOPT_POSTFIELDS => $body,
    CURLOPT_TIMEOUT => 15,
]);
$result = json_decode(curl_exec($ch), true);
$status = curl_getinfo($ch, CURLINFO_HTTP_CODE);
curl_close($ch);`
}

/** Python 3 with requests, on the server. */
export function samplePython(): string {
  const python = (value: unknown) => (value === true ? 'True' : value === false ? 'False' : JSON.stringify(value))
  const body = bodyLines(
    (name, value) => `"${name}": ${name === 'reference' ? 'f"signup-{user.id}"' : python(value)}`,
    '        ',
  )
  return `# Python 3 with the requests package, on your server only.
import os
import requests

response = requests.post(
    "${DEVELOPER_API_URL}",
    headers={"Authorization": f"Bearer {os.environ['${API_KEY_VARIABLE}']}"},
    json={
${body}
    },
    timeout=15,
)
if response.status_code != 202:
    error = response.json()["error"]
    print(response.status_code, error["code"], error["details"].get("request_id"))`
}
