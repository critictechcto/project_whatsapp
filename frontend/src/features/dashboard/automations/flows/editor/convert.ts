/**
 * Conversion between the stored flow graph (`FlowGraph`) and React Flow nodes and edges, plus the
 * edge rules of the contract: one edge per (source, source_handle), none into `start`.
 */
import type { Connection, Edge, Node } from '@xyflow/react'
import type { FlowGraph, FlowNodeType } from '../api'
import { nextEdgeId } from './ids'
import { handles, isFlowNodeType, type NodeConfig } from './nodeTypes'

export type FlowNodeData = { nodeType: FlowNodeType; config: NodeConfig }
export type EditorNode = Node<FlowNodeData, 'flow'>
export type EditorEdge = Edge

export const START_TYPE: FlowNodeType = 'start'

function toEditorNode(node: FlowGraph['nodes'][number]): EditorNode {
  return {
    id: node.id,
    type: 'flow',
    position: { x: Number(node.position?.x) || 0, y: Number(node.position?.y) || 0 },
    data: { nodeType: node.type, config: { ...(node.config ?? {}) } },
    deletable: node.type !== START_TYPE,
  }
}

export function makeEdge(id: string, source: string, sourceHandle: string, target: string): EditorEdge {
  return { id, source, sourceHandle, target }
}

export function graphToFlow(graph: FlowGraph | null | undefined): { nodes: EditorNode[]; edges: EditorEdge[] } {
  const nodes = (graph?.nodes ?? []).filter((node) => isFlowNodeType(node.type)).map(toEditorNode)
  const edges = (graph?.edges ?? []).map((edge) => makeEdge(edge.id, edge.source, edge.source_handle, edge.target))
  return { nodes, edges }
}

/** The graph to store: editor-only state (selection, sizes) is dropped and positions are rounded. */
export function flowToGraph(nodes: readonly EditorNode[], edges: readonly EditorEdge[]): FlowGraph {
  return {
    nodes: nodes.map((node) => ({
      id: node.id,
      type: node.data.nodeType,
      position: { x: Math.round(node.position.x), y: Math.round(node.position.y) },
      config: node.data.config,
    })),
    edges: edges
      .filter((edge) => edge.sourceHandle)
      .map((edge) => ({ id: edge.id, source: edge.source, source_handle: edge.sourceHandle ?? '', target: edge.target })),
  }
}

function shape(node: EditorNode) {
  return { type: node.data.nodeType, config: node.data.config }
}

/** Why a connection can't be made, or null when it can. */
export function connectionProblem(nodes: readonly EditorNode[], connection: Pick<Connection, 'source' | 'sourceHandle' | 'target'>): string | null {
  const source = nodes.find((node) => node.id === connection.source)
  const target = nodes.find((node) => node.id === connection.target)
  if (!source || !target) return 'Both ends must be steps of this flow.'
  if (target.data.nodeType === START_TYPE) return 'Nothing can lead back into Start.'
  if (!connection.sourceHandle || !handles(shape(source)).includes(connection.sourceHandle)) return 'Connect from one of the step’s outputs.'
  return null
}

/**
 * Adds an edge for `connection`, replacing any edge that already leaves the same handle.
 * Returns the edges unchanged when the connection isn't allowed.
 */
export function connectEdges(
  edges: readonly EditorEdge[],
  nodes: readonly EditorNode[],
  connection: Pick<Connection, 'source' | 'sourceHandle' | 'target'>,
): EditorEdge[] {
  if (connectionProblem(nodes, connection)) return [...edges]
  const kept = edges.filter((edge) => !(edge.source === connection.source && edge.sourceHandle === connection.sourceHandle))
  return [...kept, makeEdge(nextEdgeId(edges), connection.source, connection.sourceHandle ?? '', connection.target)]
}

/** Drops edges whose nodes are gone or whose source handle no longer exists (e.g. a removed button). */
export function pruneEdges(edges: readonly EditorEdge[], nodes: readonly EditorNode[]): EditorEdge[] {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const seen = new Set<string>()
  return edges.filter((edge) => {
    const source = byId.get(edge.source)
    const target = byId.get(edge.target)
    if (!source || !target || target.data.nodeType === START_TYPE) return false
    if (!edge.sourceHandle || !handles(shape(source)).includes(edge.sourceHandle)) return false
    const key = `${edge.source}\u0000${edge.sourceHandle}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

/** Output handles of a node that have an edge. */
export function connectedHandles(edges: readonly { source: string; sourceHandle?: string | null }[], nodeId: string): Set<string> {
  return new Set(edges.filter((edge) => edge.source === nodeId && edge.sourceHandle).map((edge) => edge.sourceHandle as string))
}
