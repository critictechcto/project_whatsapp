/** Editing operations on the editor's nodes and edges. Pure: each returns new arrays. */
import type { FlowNodeType } from '../api'
import { connectEdges, connectedHandles, pruneEdges, START_TYPE, type EditorEdge, type EditorNode } from './convert'
import { nextNodeId } from './ids'
import { estimateNodeHeight, layoutPositions, NODE_WIDTH } from './layout'
import { defaultConfig, visibleHandles, type NodeConfig } from './nodeTypes'

const GAP = 72

type Graph = { nodes: EditorNode[]; edges: EditorEdge[] }

function height(node: EditorNode): number {
  return node.measured?.height ?? estimateNodeHeight({ type: node.data.nodeType, config: node.data.config })
}

export function selectOnly<T extends { id: string; selected?: boolean }>(items: readonly T[], id: string | null): T[] {
  return items.map((item) => (Boolean(item.selected) === (item.id === id) ? item : { ...item, selected: item.id === id }))
}

/**
 * Adds a step of `type`. With `after`, it goes below that node and is connected from its first
 * free output; with `position`, it goes there; otherwise below the lowest node. The new node is
 * selected.
 */
export function addNode(
  { nodes, edges }: Graph,
  type: FlowNodeType,
  { position, after }: { position?: { x: number; y: number }; after?: string | null } = {},
): Graph & { id: string } {
  const id = nextNodeId(type, nodes)
  const source = after ? nodes.find((node) => node.id === after) : undefined
  let at = position
  if (!at && source) at = { x: source.position.x, y: source.position.y + height(source) + GAP }
  if (!at) {
    const lowest = nodes.reduce<EditorNode | null>((low, node) => (!low || node.position.y + height(node) > low.position.y + height(low) ? node : low), null)
    at = lowest ? { x: lowest.position.x, y: lowest.position.y + height(lowest) + GAP } : { x: 0, y: 0 }
  }
  const node: EditorNode = {
    id,
    type: 'flow',
    position: at,
    data: { nodeType: type, config: defaultConfig(type) },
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

/** Lays every node out top to bottom ("Tidy"), keeping the start node where it is. */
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
