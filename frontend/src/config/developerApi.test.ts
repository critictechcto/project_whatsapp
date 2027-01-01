import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  DEVELOPER_API_PATH,
  DEVELOPER_API_URL,
  sampleAccepted,
  sampleCurl,
  sampleMessageRequest,
  sampleNode,
  samplePhp,
  samplePython,
} from './developerApi'

const openapi = readFileSync(path.resolve(__dirname, '../../../backend/openapi.yml'), 'utf8').replace(/\r\n/g, '\n')

/** The property names of a component schema in backend/openapi.yml. */
function schemaProperties(name: string): string[] {
  const start = openapi.indexOf(`\n    ${name}:\n`)
  expect(start, name).toBeGreaterThan(-1)
  const rest = openapi.slice(start + name.length + 7)
  const end = rest.search(/\n {4}\S/)
  const block = end === -1 ? rest : rest.slice(0, end)
  const properties = block.indexOf('\n      properties:\n')
  expect(properties, `${name} properties`).toBeGreaterThan(-1)
  return [...block.slice(properties).matchAll(/\n {8}([a-z_]+):\n/g)].map((match) => match[1])
}

describe('the developer API as the website shows it', () => {
  it('uses the real path and host', () => {
    expect(openapi).toContain(`\n  ${DEVELOPER_API_PATH}:\n`)
    expect(DEVELOPER_API_URL).toBe(`https://app.upchatz.com${DEVELOPER_API_PATH}`)
  })

  it('sends only fields the API accepts, including every required one', () => {
    const fields = schemaProperties('DeveloperMessageRequestRequest')
    for (const field of Object.keys(sampleMessageRequest)) expect(fields, field).toContain(field)
    for (const required of ['phone', 'template', 'reference']) expect(Object.keys(sampleMessageRequest)).toContain(required)
    expect(sampleMessageRequest.whatsapp_permission).toBe(true)
  })

  it('shows the answer the API gives', () => {
    const fields = schemaProperties('DeveloperMessageAccepted')
    expect(Object.keys(sampleAccepted).sort()).toEqual([...fields].sort())
  })

  it('puts the key in the Authorization header from an environment variable, never in the sample', () => {
    const curl = sampleCurl()
    expect(curl).toContain('-H "Authorization: Bearer $UPCHATZ_API_KEY"')
    expect(curl).not.toMatch(/upc_live_[A-Za-z0-9]/)
    expect(curl).toContain(DEVELOPER_API_URL)
  })

  it.each([
    ['cURL', sampleCurl],
    ['Node', sampleNode],
    ['PHP', samplePhp],
    ['Python', samplePython],
  ])('the %s example sends the same fields to the same URL, with the key from the environment', (_, sample) => {
    const code = sample()
    const accepted = schemaProperties('DeveloperMessageRequestRequest')
    for (const field of Object.keys(sampleMessageRequest)) {
      expect(accepted, field).toContain(field)
      expect(code, field).toMatch(new RegExp(`["']?${field}["']?\\s*(:|=>)`))
    }
    expect(code).toContain(DEVELOPER_API_URL)
    expect(code).toContain('UPCHATZ_API_KEY')
    expect(code).not.toMatch(/upc_live_[A-Za-z0-9]/)
  })
})
