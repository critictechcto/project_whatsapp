/** Left-to-right auto layout ("Tidy") with dagre. Positions are React Flow's top-left corners. */
import dagre from '@dagrejs/dagre'
import { handles, type NodeShape } from './nodeTypes'

export const NODE_WIDTH = 264
/** The canvas snap grid; arrow keys move steps by one grid step. */
export const GRID = 16
const BASE_HEIGHT = 96
const HANDLE_ROW_HEIGHT = 30

/** A size for nodes React Flow hasn't measured yet. */
export function estimateNodeHeight(node: NodeShape): number {
  const outputs = handles(node).length
  return BASE_HEIGHT + (outputs > 1 ? outputs * HANDLE_ROW_HEIGHT : 0)
}

export type LayoutNode = { id: string; width?: number; height?: number }
export type LayoutEdge = { source: string; target: string; sourceHandle?: string | null }
export type Position = { x: number; y: number }

export function layoutPositions(
  nodes: readonly LayoutNode[],
  edges: readonly LayoutEdge[],
  { nodeSep = 40, rankSep = 96 }: { nodeSep?: number; rankSep?: number } = {},
): Record<string, Position> {
  const graph = new dagre.graphlib.Graph({ multigraph: true })
  graph.setGraph({ rankdir: 'LR', nodesep: nodeSep, ranksep: rankSep, marginx: 0, marginy: 0 })
  graph.setDefaultEdgeLabel(() => ({}))
  const sizes = new Map<string, { width: number; height: number }>()
  for (const node of nodes) {
    const size = { width: node.width ?? NODE_WIDTH, height: node.height ?? BASE_HEIGHT }
    sizes.set(node.id, size)
    graph.setNode(node.id, { ...size })
  }
  edges.forEach((edge, index) => {
    if (sizes.has(edge.source) && sizes.has(edge.target) && edge.source !== edge.target) {
      graph.setEdge(edge.source, edge.target, {}, `${edge.sourceHandle ?? ''}#${index}`)
    }
  })
  dagre.layout(graph)

  const positions: Record<string, Position> = {}
  for (const node of nodes) {
    const laid = graph.node(node.id)
    const size = sizes.get(node.id) ?? { width: NODE_WIDTH, height: BASE_HEIGHT }
    positions[node.id] = { x: Math.round(laid.x - size.width / 2), y: Math.round(laid.y - size.height / 2) }
  }
  return positions
}
