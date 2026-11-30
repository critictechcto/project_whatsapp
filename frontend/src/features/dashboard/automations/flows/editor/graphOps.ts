/** Editing operations on the editor's nodes and edges. Pure: each returns new arrays. */
import type { FlowNodeType } from '../api'
import { connectEdges, connectedHandles, pruneEdges, START_TYPE, type EditorEdge, type EditorNode } from './convert'
import { nextNodeId } from './ids'
import { estimateNodeHeight, layoutPositions, NODE_WIDTH } from './layout'
import { defaultConfig, visibleHandles, type NodeConfig } from './nodeTypes'

/** Space between a step and the one it leads to (horizontal) and between stacked steps (vertical). */
const GAP = 96
const ROW_GAP = 32

type Graph = { nodes: EditorNode[]; edges: EditorEdge[] }
type Point = { x: number; y: number }

function height(node: EditorNode): number {
  return node.measured?.height ?? estimateNodeHeight({ type: node.data.nodeType, config: node.data.config })
}

function width(node: EditorNode): number {
  return node.measured?.width ?? NODE_WIDTH
}

/** `at`, moved down past any step it would overlap (a new step of `newHeight`). */
function freeSpot(nodes: readonly EditorNode[], at: Point, newHeight: number): Point {
  const spot = { ...at }
  for (let guard = 0; guard < nodes.length + 1; guard += 1) {
    const blocker = nodes.find(
      (node) =>
        node.position.x < spot.x + NODE_WIDTH &&
        spot.x < node.position.x + width(node) &&
        node.position.y < spot.y + newHeight &&
        spot.y < node.position.y + height(node),
    )
    if (!blocker) break
    spot.y = blocker.position.y + height(blocker) + ROW_GAP
  }
  return spot
}

export function selectOnly<T extends { id: string; selected?: boolean }>(items: readonly T[], id: string | null): T[] {
  return items.map((item) => (Boolean(item.selected) === (item.id === id) ? item : { ...item, selected: item.id === id }))
}

/**
 * Adds a step of `type`. With `after`, it goes to the right of that node (below any step already
 * there) and is connected from its first free output; with `position`, it goes there; otherwise
 * to the right of the rightmost node. The new node is selected.
 */
export function addNode(
  { nodes, edges }: Graph,
  type: FlowNodeType,
  { position, after }: { position?: Point; after?: string | null } = {},
): Graph & { id: string } {
  const id = nextNodeId(type, nodes)
  const source = after ? nodes.find((node) => node.id === after) : undefined
  const config = defaultConfig(type)
  const newHeight = estimateNodeHeight({ type, config })
  let at = position
  if (!at && source) at = freeSpot(nodes, { x: source.position.x + width(source) + GAP, y: source.position.y }, newHeight)
  if (!at) {
    const rightmost = nodes.reduce<EditorNode | null>((right, node) => (!right || node.position.x + width(node) > right.position.x + width(right) ? node : right), null)
    at = rightmost ? freeSpot(nodes, { x: rightmost.position.x + width(rightmost) + GAP, y: rightmost.position.y }, newHeight) : { x: 0, y: 0 }
  }
  const node: EditorNode = {
    id,
    type: 'flow',
    position: at,
    data: { nodeType: type, config },
    deletable: true,
    selected: true,
  }
  const nextNodes = [...selectOnly(nodes, null), node]
  let nextEdges = edges.map((edge) => (edge.selected ? { ...edge, selected: false } : edge))
  if (source) {
    const shape = { type: source.data.nodeType, config: source.data.config }
    const used = connectedHandles(edges, source.id)
    const free = visibleHandles(shape, used).find((handle) => !used.has(handle))
    if (free) nextEdges = connectEdges(nextEdges, nextNodes, { source: source.id, sourceHandle: free, target: id })
  }
  return { nodes: nextNodes, edges: nextEdges, id }
}

/** A copy of a step (not `start`), offset a little and selected. */
export function duplicateNode({ nodes, edges }: Graph, id: string): Graph & { id: string | null } {
  const original = nodes.find((node) => node.id === id)
  if (!original || original.data.nodeType === START_TYPE) return { nodes, edges, id: null }
  const copyId = nextNodeId(original.data.nodeType, nodes)
  const copy: EditorNode = {
    id: copyId,
    type: 'flow',
    position: { x: original.position.x + 40, y: original.position.y + 40 },
    data: { nodeType: original.data.nodeType, config: structuredClone(original.data.config) },
    deletable: true,
    selected: true,
  }
  return { nodes: [...selectOnly(nodes, null), copy], edges, id: copyId }
}

/** Removes steps (never `start`) and the edges touching them. */
export function removeNodes({ nodes, edges }: Graph, ids: readonly string[]): Graph {
  const doomed = new Set(ids.filter((id) => nodes.find((node) => node.id === id)?.data.nodeType !== START_TYPE))
  const kept = nodes.filter((node) => !doomed.has(node.id))
  return { nodes: kept, edges: edges.filter((edge) => !doomed.has(edge.source) && !doomed.has(edge.target)) }
}

/** Replaces a node's config and drops edges from outputs that no longer exist. Unchanged input is returned as is. */
export function updateNodeConfig({ nodes, edges }: Graph, id: string, config: NodeConfig): Graph {
  const node = nodes.find((item) => item.id === id)
  if (!node || JSON.stringify(node.data.config) === JSON.stringify(config)) return { nodes, edges }
  const nextNodes = nodes.map((item) => (item.id === id ? { ...item, data: { ...item.data, config } } : item))
  const pruned = pruneEdges(edges, nextNodes)
  return { nodes: nextNodes, edges: pruned.length === edges.length ? edges : pruned }
}

/** The graph with a start step; a stored graph without one gets one at the origin. */
export function withStart({ nodes, edges }: Graph): Graph {
  if (nodes.some((node) => node.data.nodeType === START_TYPE)) return { nodes, edges }
  const start: EditorNode = {
    id: 'start',
    type: 'flow',
    position: { x: 0, y: 0 },
    data: { nodeType: START_TYPE, config: defaultConfig(START_TYPE) },
    deletable: false,
  }
  return { nodes: [start, ...nodes], edges }
}

/** Steps copied with Ctrl+C: never `start`, with only the edges between copied steps. */
export type Clipboard = { nodes: EditorNode[]; edges: EditorEdge[] }

export function copySelection({ nodes, edges }: Graph): Clipboard | null {
  const picked = nodes.filter((node) => node.selected && node.data.nodeType !== START_TYPE)
  if (!picked.length) return null
  const ids = new Set(picked.map((node) => node.id))
  return {
    nodes: picked.map((node) => ({ ...node, data: { ...node.data, config: structuredClone(node.data.config) } })),
    edges: edges.filter((edge) => ids.has(edge.source) && ids.has(edge.target)),
  }
}

/**
 * Adds a copy of `clip` with new ids, its top-left corner at `at` (or offset from the originals by
 * `offset`). The pasted steps become the selection.
 */
export function pasteNodes({ nodes, edges }: Graph, clip: Clipboard, { at, offset = 40 }: { at?: Point; offset?: number } = {}): Graph & { ids: string[] } {
  if (!clip.nodes.length) return { nodes, edges, ids: [] }
  const left = Math.min(...clip.nodes.map((node) => node.position.x))
  const top = Math.min(...clip.nodes.map((node) => node.position.y))
  const dx = at ? at.x - left : offset
  const dy = at ? at.y - top : offset
  const nextNodes = [...selectOnly(nodes, null)]
  const idMap = new Map<string, string>()
  for (const original of clip.nodes) {
    const id = nextNodeId(original.data.nodeType, nextNodes)
    idMap.set(original.id, id)
    nextNodes.push({
      id,
      type: 'flow',
      position: { x: Math.round(original.position.x + dx), y: Math.round(original.position.y + dy) },
      data: { nodeType: original.data.nodeType, config: structuredClone(original.data.config) },
      deletable: true,
      selected: true,
    })
  }
  let nextEdges = edges.map((edge) => (edge.selected ? { ...edge, selected: false } : edge))
  for (const edge of clip.edges) {
    const source = idMap.get(edge.source)
    const target = idMap.get(edge.target)
    if (source && target) nextEdges = connectEdges(nextEdges, nextNodes, { source, sourceHandle: edge.sourceHandle ?? null, target })
  }
  return { nodes: nextNodes, edges: nextEdges, ids: [...idMap.values()] }
}

/** Moves the selected steps by (dx, dy). Unchanged when nothing is selected. */
export function moveSelected({ nodes, edges }: Graph, dx: number, dy: number): Graph {
  if (!nodes.some((node) => node.selected)) return { nodes, edges }
  return { nodes: nodes.map((node) => (node.selected ? { ...node, position: { x: node.position.x + dx, y: node.position.y + dy } } : node)), edges }
}

/** Selects every step (and no edges). */
export function selectAll({ nodes, edges }: Graph): Graph {
  return { nodes: nodes.map((node) => (node.selected ? node : { ...node, selected: true })), edges: edges.map((edge) => (edge.selected ? { ...edge, selected: false } : edge)) }
}

/** Clears the selection of steps and edges. */
export function clearSelection({ nodes, edges }: Graph): Graph {
  return { nodes: selectOnly(nodes, null), edges: edges.map((edge) => (edge.selected ? { ...edge, selected: false } : edge)) }
}

/** Lays every node out left to right ("Tidy"), keeping the start node where it is. */
export function tidy({ nodes, edges }: Graph): Graph {
  const positions = layoutPositions(
    nodes.map((node) => ({ id: node.id, width: node.measured?.width ?? NODE_WIDTH, height: height(node) })),
    edges,
  )
  const start = nodes.find((node) => node.data.nodeType === START_TYPE)
  const anchor = start ? positions[start.id] : undefined
  const dx = start && anchor ? start.position.x - anchor.x : 0
  const dy = start && anchor ? start.position.y - anchor.y : 0
  return {
    nodes: nodes.map((node) => {
      const laid = positions[node.id]
      return laid ? { ...node, position: { x: laid.x + dx, y: laid.y + dy } } : node
    }),
    edges,
  }
}
