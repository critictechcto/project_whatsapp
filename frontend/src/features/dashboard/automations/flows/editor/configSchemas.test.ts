import { describe, expect, it } from 'vitest'
import { configIssues, normalizeConfig, waitMinutes, withDefaults } from './configSchemas'
import { defaultConfig, nodeTypes } from './nodeTypes'

const messages = (...args: Parameters<typeof configIssues>) => configIssues(...args).map((issue) => issue.message)

describe('config schemas', () => {
  it('accepts every default config that needs no input', () => {
    for (const type of ['start', 'end', 'wait', 'send_store', 'handover', 'opt_in_request', 'set_contact_field'] as const) expect(configIssues(type, defaultConfig(type))).toEqual([])
  })

  it('flags empty configs of steps that need input', () => {
    for (const type of nodeTypes.filter((t) => !['start', 'end', 'wait', 'send_store', 'handover', 'opt_in_request', 'set_contact_field'].includes(t))) {
      expect(configIssues(type, defaultConfig(type)).length, type).toBeGreaterThan(0)
    }
  })

  it('needs keywords for a keyword start', () => {
    expect(configIssues('start', { trigger: 'keyword', keywords: [], keyword_match: 'exact' })).not.toEqual([])
    expect(configIssues('start', { trigger: 'keyword', keywords: ['menu'], keyword_match: 'exact' })).toEqual([])
  })

  it('checks button titles: 1 to 20 characters and unique', () => {
    const config = (titles: string[]) => ({ text: 'Pick', buttons: titles.map((title, i) => ({ id: `b${i + 1}`, title })), no_reply_minutes: null })
    expect(configIssues('send_buttons', config(['Menu', 'Prices']))).toEqual([])
    expect(configIssues('send_buttons', config(['Menu', 'menu']))).not.toEqual([])
    expect(configIssues('send_buttons', config(['x'.repeat(21)]))).not.toEqual([])
    expect(configIssues('send_buttons', config(['a', 'b', 'c', 'd']))).not.toEqual([])
  })

  it('checks lists, questions, waits and media', () => {
    const rows = Array.from({ length: 11 }, (_, i) => ({ id: `r${i + 1}`, title: `Row ${i + 1}`, description: '' }))
    expect(configIssues('send_list', { text: 'Pick', button_label: 'Choose', rows })).not.toEqual([])
    expect(configIssues('send_list', { text: 'Pick', button_label: 'Choose', rows: rows.slice(0, 2) })).toEqual([])

    expect(configIssues('ask_question', { text: 'City?', save_to: { kind: 'variable', key: 'City name' } })).not.toEqual([])
    expect(configIssues('ask_question', { text: 'City?', save_to: { kind: 'variable', key: 'city' } })).toEqual([])
    expect(configIssues('ask_question', { text: 'Name?', save_to: { kind: 'contact_name' } })).toEqual([])

    expect(waitMinutes({ amount: 2, unit: 'days' })).toBe(2880)
    expect(configIssues('wait', { amount: 31, unit: 'days' })).not.toEqual([])

    expect(messages('send_message', { text: '', media_id: null, media_type: null }).join(' ')).toMatch(/attach a file/)
    expect(configIssues('send_message', { text: '', media_id: 'f1', media_type: 'image', media_name: 'menu.jpg' })).toEqual([])
    expect(messages('send_message', { text: 'x'.repeat(1025), media_id: 'f1', media_type: 'image' }).join(' ')).toMatch(/caption/)
  })
})

describe('form values', () => {
  it('fills defaults for the form and keeps only the used fields when storing', () => {
    expect(withDefaults('ask_question', { text: 'Name?', save_to: { kind: 'contact_name' } }).save_to).toEqual({ kind: 'contact_name', key: '' })
    expect(normalizeConfig('ask_question', withDefaults('ask_question', { text: 'Name?', save_to: { kind: 'contact_name' } })).save_to).toEqual({
      kind: 'contact_name',
    })
    expect(normalizeConfig('condition', { test: 'has_tag', tag_id: 't1', values: ['x'], variable: 'v', value: '' })).toEqual({ test: 'has_tag', tag_id: 't1' })
    expect(normalizeConfig('start', { trigger: 'manual', keywords: ['menu'], keyword_match: 'exact' })).toEqual({
      trigger: 'manual',
      keywords: [],
      keyword_match: 'exact',
    })
    expect(normalizeConfig('send_message', { text: 'Hi', media_id: '', media_type: 'image', media_name: 'a.pdf' })).toEqual({
      text: 'Hi',
      media_id: null,
      media_type: null,
      media_name: '',
    })
    expect(normalizeConfig('send_message', { text: '', media_id: 'f1', media_type: 'document', media_name: 'menu.pdf' })).toEqual({
      text: '',
      media_id: 'f1',
      media_type: 'document',
      media_name: 'menu.pdf',
    })
    expect(normalizeConfig('send_buttons', { text: 'x', buttons: [], no_reply_minutes: Number.NaN }).no_reply_minutes).toBeNull()
  })
})
