/** The short preview on a node card. */
import type { FlowNodeType } from '../api'
import { waitMinutes } from './configSchemas'
import type { NodeConfig } from './nodeTypes'

export const triggerLabels: Record<string, string> = {
  keyword: 'Keyword',
  first_inbound: 'First message',
  new_contact: 'New contact',
  manual: 'Manual only',
}

const str = (value: unknown) => (typeof value === 'string' ? value.trim() : '')
const list = (value: unknown) => (Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [])
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export function truncate(text: string, max = 110): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > max ? `${flat.slice(0, max - 1).trimEnd()}…` : flat
}

export function waitLabel(config: NodeConfig): string {
  const amount = typeof config.amount === 'number' ? config.amount : 0
  const unit = str(config.unit) || 'minutes'
  const singular = unit.replace(/s$/, '')
  return amount ? `Wait ${amount} ${amount === 1 ? singular : unit}` : 'Wait'
}

const saveToLabels: Record<string, string> = { contact_name: 'the contact’s name', contact_email: 'the contact’s email' }
const conditionLabels: Record<string, string> = {
  variable_equals: 'equals',
  variable_contains: 'contains',
}
const storeLabels: Record<string, string> = { shop_menu: 'Shop menu', catalog: 'Catalog', collection: 'A collection' }
const fieldLabels: Record<string, string> = { name: 'Name', email: 'Email' }

/** One or two lines describing what the step does; empty when there's nothing to say yet. */
export function nodeSummary(type: FlowNodeType, config: NodeConfig | null | undefined): string {
  const c = config ?? {}
  switch (type) {
    case 'start': {
      const trigger = str(c.trigger) || 'manual'
      const keywords = list(c.keywords)
      if (trigger === 'keyword') return keywords.length ? `Keyword: ${truncate(keywords.join(', '), 80)}` : 'Keyword: none yet'
      return triggerLabels[trigger] ?? trigger
    }
    case 'send_message': {
      const text = str(c.text)
      if (text) return truncate(text)
      if (str(c.media_id)) return str(c.media_name) || (c.media_type === 'video' ? 'Video' : c.media_type === 'document' ? 'Document' : 'Image')
      return ''
    }
    case 'send_buttons':
    case 'send_list':
    case 'opt_in_request':
    case 'handover':
      return truncate(str(c.text)) || (type === 'handover' ? 'Hands the chat to your team' : '')
    case 'ask_question': {
      const text = str(c.text)
      const saveTo = (c.save_to ?? {}) as { kind?: unknown; key?: unknown }
      const kind = str(saveTo.kind)
      const key = str(saveTo.key)
      const target = kind === 'variable' ? (key ? `{{${key}}}` : '') : kind === 'attribute' ? (key ? `attribute ${key}` : '') : (saveToLabels[kind] ?? '')
      return [truncate(text, 90), target ? `Saves to ${target}` : ''].filter(Boolean).join(' · ')
    }
    case 'condition': {
      const test = str(c.test)
      if (test === 'reply_contains') {
        const words = list(c.values)
        return words.length ? `Reply has: ${truncate(words.join(', '), 80)}` : 'Reply has: no words yet'
      }
      if (test === 'variable_empty') return `{{${str(c.variable) || '…'}}} is empty`
      if (test in conditionLabels) return `{{${str(c.variable) || '…'}}} ${conditionLabels[test]} “${truncate(str(c.value), 40)}”`
      if (test === 'has_tag') return 'Contact has a tag'
      if (test === 'business_hours') return 'During business hours'
      return ''
    }
    case 'add_tags':
    case 'remove_tags': {
      const count = list(c.tag_ids).length
      return count ? plural(count, 'tag') : ''
    }
    case 'set_contact_field': {
      const field = str(c.field)
      const name = field === 'attribute' ? str(c.key) || 'attribute' : (fieldLabels[field] ?? field)
      return `${name} = ${truncate(str(c.value), 60) || '(empty)'}`
    }
    case 'assign':
      return str(c.user_id) ? 'Assigns the chat to a team member' : ''
    case 'send_template':
      return str(c.template_id) ? 'Approved template' : ''
    case 'send_store':
      return storeLabels[str(c.kind)] ?? ''
    case 'wait':
      return waitMinutes(c) ? waitLabel(c) : ''
    case 'go_to_flow':
      return str(c.flow_id) ? 'Starts another flow' : ''
    case 'end':
      return 'Ends the chat flow'
  }
}
