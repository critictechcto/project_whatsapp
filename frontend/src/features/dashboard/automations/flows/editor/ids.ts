/** Ids for nodes, edges, buttons and rows: `^[A-Za-z0-9_-]{1,40}$`, unique within their list. */

export const ID_PATTERN = /^[A-Za-z0-9_-]{1,40}$/
export const MAX_ID_LENGTH = 40

export function isValidId(id: string): boolean {
  return ID_PATTERN.test(id)
}

/**
 * The lowest free `<prefix><separator><n>` (n ≥ 1), e.g. `send_message_3`, `e7` or `b2`.
 * The prefix is cleaned to allowed characters and shortened so the id stays within 40 characters.
 */
export function nextId(prefix: string, taken: Iterable<string>, separator = '_'): string {
  const used = new Set(taken)
  const clean = prefix.replace(/[^A-Za-z0-9_-]/g, '') || 'n'
  for (let n = 1; ; n += 1) {
    const suffix = `${separator}${n}`
    const id = `${clean.slice(0, MAX_ID_LENGTH - suffix.length)}${suffix}`
    if (!used.has(id)) return id
  }
}

export function nextNodeId(type: string, nodes: readonly { id: string }[]): string {
  return nextId(type, nodes.map((node) => node.id))
}

export function nextEdgeId(edges: readonly { id: string }[]): string {
  return nextId('e', edges.map((edge) => edge.id), '')
}

/** Button (`b1`) and list row (`r1`) ids within one node. */
export function nextOptionId(kind: 'button' | 'row', existing: readonly { id?: unknown }[]): string {
  return nextId(kind === 'button' ? 'b' : 'r', existing.map((option) => String(option.id ?? '')), '')
}
