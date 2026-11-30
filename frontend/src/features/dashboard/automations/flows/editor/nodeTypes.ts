/**
 * Node types of a flow graph (docs/contracts/flows.md, "Node types"): palette metadata, default
 * configs and the output handles of a node. `handles` and `requiredHandles` mirror
 * `backend/apps/automations/flows/spec.py`; keep them in step.
 */
import {
  BellRing,
  CircleStop,
  FileText,
  Forward,
  Headset,
  Hourglass,
  List,
  MessageCircleQuestion,
  MessageSquareText,
  Play,
  Split,
  SquareMousePointer,
  Store,
  Tag,
  TagPlus,
  UserCheck,
  UserPen,
  type LucideIcon,
} from 'lucide-react'
import type { FlowNodeType } from '../api'

export type NodeConfig = Record<string, unknown>
/** The parts of a node that decide its handles. */
export type NodeShape = { type: FlowNodeType; config?: NodeConfig | null }

export type PaletteGroup = 'messages' | 'logic' | 'contact' | 'store' | 'timing' | 'end'

export const paletteGroups: readonly { id: PaletteGroup; label: string }[] = [
  { id: 'messages', label: 'Messages' },
  { id: 'logic', label: 'Questions and logic' },
  { id: 'contact', label: 'Contact and team' },
  { id: 'store', label: 'Store' },
  { id: 'timing', label: 'Timing' },
  { id: 'end', label: 'End' },
]

type NodeTypeInfo = {
  label: string
  /** One line for the palette. */
  description: string
  /** Null for `start`, which is never added from the palette. */
  group: PaletteGroup | null
  icon: LucideIcon
}

export const nodeTypeInfo: Record<FlowNodeType, NodeTypeInfo> = {
  start: { label: 'Start', description: 'What starts the flow.', group: null, icon: Play },
  send_message: { label: 'Send message', description: 'Text, an image or a document.', group: 'messages', icon: MessageSquareText },
  send_buttons: { label: 'Buttons', description: 'A message with up to 3 reply buttons.', group: 'messages', icon: SquareMousePointer },
  send_list: { label: 'List', description: 'A menu of up to 10 options.', group: 'messages', icon: List },
  send_template: { label: 'Send template', description: 'An approved template, at any time.', group: 'messages', icon: FileText },
  opt_in_request: { label: 'Ask to opt in', description: 'Asks for marketing consent with two buttons.', group: 'messages', icon: BellRing },
  ask_question: { label: 'Ask a question', description: 'Saves the answer to a variable or the contact.', group: 'logic', icon: MessageCircleQuestion },
  condition: { label: 'Condition', description: 'Goes one way or another.', group: 'logic', icon: Split },
  add_tags: { label: 'Add tags', description: 'Tags the contact.', group: 'contact', icon: TagPlus },
  remove_tags: { label: 'Remove tags', description: 'Removes tags from the contact.', group: 'contact', icon: Tag },
  set_contact_field: { label: 'Update contact', description: 'Sets the name, email or an attribute.', group: 'contact', icon: UserPen },
  assign: { label: 'Assign', description: 'Assigns the chat to a team member.', group: 'contact', icon: UserCheck },
  handover: { label: 'Hand over to team', description: 'Ends the flow so a person can reply.', group: 'contact', icon: Headset },
  send_store: { label: 'Send store', description: 'Shop menu, catalog or a collection.', group: 'store', icon: Store },
  wait: { label: 'Wait', description: 'Pauses before the next step.', group: 'timing', icon: Hourglass },
  go_to_flow: { label: 'Go to flow', description: 'Ends this flow and starts another.', group: 'end', icon: Forward },
  end: { label: 'End', description: 'Ends the flow.', group: 'end', icon: CircleStop },
}

export const nodeTypes = Object.keys(nodeTypeInfo) as FlowNodeType[]
/** Types offered in the palette, in palette order. */
export const paletteTypes = paletteGroups.flatMap((group) => nodeTypes.filter((type) => nodeTypeInfo[type].group === group.id))

// Meta's limits and the rule defaults reused by the opt-in node.
export const DEFAULT_YES_LABEL = 'Yes, send offers'
/** Files a Send message step can attach; they go out as real WhatsApp media. */
export const MEDIA_KINDS = ['image', 'video', 'document'] as const
export type MediaKind = (typeof MEDIA_KINDS)[number]
/** With a file, the text is its caption (limit set by Meta). */
export const MAX_CAPTION = 1024

export const DEFAULT_NO_LABEL = 'No thanks'
export const DEFAULT_OPT_IN_TEXT = 'Would you like new arrivals and offers from us on WhatsApp? You can reply STOP anytime to stop them.'

export function defaultConfig(type: FlowNodeType): NodeConfig {
  switch (type) {
    case 'start':
      return { trigger: 'manual', keywords: [], keyword_match: 'exact' }
    case 'send_message':
      return { text: '', media_id: null, media_type: null, media_name: '' }
    case 'send_buttons':
      return { text: '', header: '', footer: '', buttons: [{ id: 'b1', title: '' }], no_reply_minutes: null }
    case 'send_list':
      return { text: '', header: '', footer: '', button_label: 'Choose', rows: [{ id: 'r1', title: '', description: '' }], no_reply_minutes: null }
    case 'ask_question':
      return { text: '', save_to: { kind: 'variable', key: '' }, answer_type: 'text', retries: 2, retry_text: '', timeout_minutes: null }
    case 'condition':
      return { test: 'reply_contains', values: [] }
    case 'add_tags':
    case 'remove_tags':
      return { tag_ids: [] }
    case 'set_contact_field':
      return { field: 'name', value: '' }
    case 'assign':
      return { user_id: '' }
    case 'handover':
      return { text: '', user_id: null }
    case 'opt_in_request':
      return {
        text: DEFAULT_OPT_IN_TEXT,
        yes_label: DEFAULT_YES_LABEL,
        no_label: DEFAULT_NO_LABEL,
        confirmation_text: '',
        decline_text: '',
        no_reply_minutes: null,
      }
    case 'send_template':
      return { template_id: '', body_params: [] }
    case 'send_store':
      return { kind: 'shop_menu' }
    case 'wait':
      return { amount: 1, unit: 'hours' }
    case 'go_to_flow':
      return { flow_id: '' }
    case 'end':
      return {}
  }
}

// Fixed output handles per type; buttons and rows add one handle per option (spec.py `_FIXED_HANDLES`).
const FIXED_HANDLES: Record<FlowNodeType, readonly string[]> = {
  start: ['next'],
  send_message: ['next'],
  send_buttons: ['other', 'no_reply'],
  send_list: ['other', 'no_reply'],
  ask_question: ['answered', 'invalid', 'timeout'],
  condition: ['yes', 'no'],
  add_tags: ['next'],
  remove_tags: ['next'],
  set_contact_field: ['next'],
  assign: ['next'],
  handover: [],
  opt_in_request: ['yes', 'no', 'no_reply'],
  send_template: ['next', 'failed'],
  send_store: [],
  wait: ['next'],
  go_to_flow: [],
  end: [],
}
const REQUIRED_HANDLES = new Set(['next', 'answered', 'yes', 'no'])
const OPTIONAL_PER_TYPE: Partial<Record<FlowNodeType, ReadonlySet<string>>> = { opt_in_request: new Set(['yes', 'no', 'no_reply']) }
/** Handles that only lead anywhere when a timer is set, with the config key of that timer. */
const TIMER_HANDLES: Partial<Record<FlowNodeType, { handle: string; key: string }>> = {
  send_buttons: { handle: 'no_reply', key: 'no_reply_minutes' },
  send_list: { handle: 'no_reply', key: 'no_reply_minutes' },
  opt_in_request: { handle: 'no_reply', key: 'no_reply_minutes' },
  ask_question: { handle: 'timeout', key: 'timeout_minutes' },
}

export const buttonHandle = (optionId: string) => `button:${optionId}`
export const rowHandle = (optionId: string) => `row:${optionId}`

type Option = { id?: unknown; title?: unknown; description?: unknown }

export function options(config: NodeConfig | null | undefined, key: 'buttons' | 'rows'): Option[] {
  const value = config?.[key]
  return Array.isArray(value) ? value.filter((item): item is Option => typeof item === 'object' && item !== null) : []
}

/** All output handles of `node`, in display order (spec.py `handles`). */
export function handles(node: NodeShape): string[] {
  const fixed = FIXED_HANDLES[node.type] ?? []
  if (node.type === 'send_buttons') return [...options(node.config, 'buttons').map((b) => buttonHandle(String(b.id ?? ''))), ...fixed]
  if (node.type === 'send_list') return [...options(node.config, 'rows').map((r) => rowHandle(String(r.id ?? ''))), ...fixed]
  return [...fixed]
}

/** Handles that must have an edge before the flow can be published (spec.py `required_handles`). */
export function requiredHandles(node: NodeShape): string[] {
  const optional = OPTIONAL_PER_TYPE[node.type]
  return handles(node).filter(
    (handle) => !optional?.has(handle) && (REQUIRED_HANDLES.has(handle) || handle.startsWith('button:') || handle.startsWith('row:')),
  )
}

/**
 * Handles drawn on the canvas: `no_reply` and `timeout` only when their timer is set, unless an
 * edge already leaves them (so it can still be seen and removed).
 */
export function visibleHandles(node: NodeShape, connected: ReadonlySet<string> = new Set()): string[] {
  const timer = TIMER_HANDLES[node.type]
  return handles(node).filter((handle) => {
    if (!timer || handle !== timer.handle) return true
    const minutes = node.config?.[timer.key]
    return (typeof minutes === 'number' && minutes > 0) || connected.has(handle)
  })
}

const handleNames: Record<string, string> = {
  next: 'Next',
  other: 'Anything else',
  no_reply: 'No reply',
  answered: 'Answered',
  invalid: 'Invalid answer',
  timeout: 'Timed out',
  yes: 'Yes',
  no: 'No',
  failed: 'Failed',
}

/** A short label for a handle: the button or row title, else a name per handle. */
export function handleLabel(node: NodeShape, handle: string): string {
  const [kind, optionId] = handle.includes(':') ? handle.split(/:(.*)/s) : [handle, '']
  if (kind === 'button' || kind === 'row') {
    const option = options(node.config, kind === 'button' ? 'buttons' : 'rows').find((item) => String(item.id) === optionId)
    const title = typeof option?.title === 'string' ? option.title.trim() : ''
    return title || (kind === 'button' ? 'Untitled button' : 'Untitled row')
  }
  if (node.type === 'opt_in_request' && (handle === 'yes' || handle === 'no')) {
    const label = node.config?.[handle === 'yes' ? 'yes_label' : 'no_label']
    return typeof label === 'string' && label.trim() ? label.trim() : handle === 'yes' ? DEFAULT_YES_LABEL : DEFAULT_NO_LABEL
  }
  return handleNames[handle] ?? handle
}

/** Node types whose next node is reached only after the customer acts or a timer runs out. */
export const WAITING_NODE_TYPES: ReadonlySet<FlowNodeType> = new Set(['send_buttons', 'send_list', 'ask_question', 'opt_in_request', 'wait'])

export function isFlowNodeType(value: unknown): value is FlowNodeType {
  return typeof value === 'string' && value in nodeTypeInfo
}
