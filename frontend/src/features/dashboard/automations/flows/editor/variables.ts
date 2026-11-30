/** `{{variable}}` placeholders: the names a step can use and inserting them into text. */
import type { FlowGraph } from '../api'

export const VARIABLE_NAME_PATTERN = /^[a-z][a-z0-9_]{0,39}$/
export const PLACEHOLDER_PATTERN = /\{\{\s*([A-Za-z0-9_.]{1,80})\s*\}\}/g
export const BUILTIN_VARIABLES = ['contact.name', 'contact.phone', 'contact.email', 'last_reply'] as const
export const ATTRIBUTE_PREFIX = 'attr.'

export const builtinLabels: Record<(typeof BUILTIN_VARIABLES)[number], string> = {
  'contact.name': 'Contact name',
  'contact.phone': 'Contact phone',
  'contact.email': 'Contact email',
  last_reply: "Customer's last reply",
}

/** Names used in `text` (`{{ name }}` → `name`). */
export function placeholders(text: string | null | undefined): string[] {
  return [...(text ?? '').matchAll(PLACEHOLDER_PATTERN)].map((match) => match[1])
}

/** Ids of every node with a path to `nodeId` (not including it unless it sits on a cycle). */
export function upstreamNodeIds(graph: Pick<FlowGraph, 'edges'>, nodeId: string): Set<string> {
  const incoming = new Map<string, string[]>()
  for (const edge of graph.edges) incoming.set(edge.target, [...(incoming.get(edge.target) ?? []), edge.source])
  const seen = new Set<string>()
  const queue = [...(incoming.get(nodeId) ?? [])]
  while (queue.length) {
    const id = queue.shift() as string
    if (seen.has(id)) continue
    seen.add(id)
    queue.push(...(incoming.get(id) ?? []))
  }
  return seen
}

/** The flow variable an `ask_question` config saves to, or null. */
export function savedVariable(config: Record<string, unknown> | undefined): string | null {
  const saveTo = config?.save_to
  if (typeof saveTo !== 'object' || saveTo === null) return null
  const { kind, key } = saveTo as { kind?: unknown; key?: unknown }
  return kind === 'variable' && typeof key === 'string' && VARIABLE_NAME_PATTERN.test(key) ? key : null
}

/** Variables saved by `ask_question` steps that come before `nodeId`, sorted. */
export function variablesBefore(graph: FlowGraph, nodeId: string): string[] {
  const upstream = upstreamNodeIds(graph, nodeId)
  const names = new Set<string>()
  for (const node of graph.nodes) {
    if (node.type !== 'ask_question' || !upstream.has(node.id)) continue
    const name = savedVariable(node.config)
    if (name) names.add(name)
  }
  return [...names].sort()
}

/** Every variable saved anywhere in the flow, sorted (for condition tests). */
export function allVariables(graph: FlowGraph): string[] {
  return [...new Set(graph.nodes.filter((node) => node.type === 'ask_question').map((node) => savedVariable(node.config)).filter(Boolean) as string[])].sort()
}

/** Inserts `{{name}}` over the selection; returns the new text and where the caret goes. */
export function insertPlaceholder(text: string, name: string, start = text.length, end = start): { text: string; caret: number } {
  const token = `{{${name}}}`
  const from = Math.max(0, Math.min(start, text.length))
  const to = Math.max(from, Math.min(end, text.length))
  const next = `${text.slice(0, from)}${token}${text.slice(to)}`
  // For `attr.` the caret lands before the closing braces so the key can be typed.
  const caret = name === ATTRIBUTE_PREFIX ? from + token.length - 2 : from + token.length
  return { text: next, caret }
}
