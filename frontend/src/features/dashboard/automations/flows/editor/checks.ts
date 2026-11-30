/**
 * Light client-side checks shown on the node cards before the server's validate runs: required
 * outputs left unconnected and an empty or invalid config. The server's publish checks
 * (`flows/graph.py`) remain the source of truth.
 */
import type { FlowGraph, FlowIssue } from '../api'
import { configIssues } from './configSchemas'
import { handleLabel, requiredHandles } from './nodeTypes'

export type NodeProblem = { kind: 'handle'; handle: string; message: string } | { kind: 'config'; field: string; message: string }

export function nodeProblems(node: FlowGraph['nodes'][number], edges: FlowGraph['edges']): NodeProblem[] {
  const connected = new Set(edges.filter((edge) => edge.source === node.id).map((edge) => edge.source_handle))
  const shape = { type: node.type, config: node.config }
  const handleProblems: NodeProblem[] = requiredHandles(shape)
    .filter((handle) => !connected.has(handle))
    .map((handle) => ({ kind: 'handle', handle, message: `Connect “${handleLabel(shape, handle)}” to a next step.` }))
  const seen = new Set<string>()
  const configProblems: NodeProblem[] = []
  for (const issue of configIssues(node.type, node.config)) {
    if (seen.has(issue.message)) continue
    seen.add(issue.message)
    configProblems.push({ kind: 'config', field: issue.field, message: issue.message })
  }
  return [...configProblems, ...handleProblems]
}

/** Problems per node id; nodes without problems are left out. */
export function clientChecks(graph: FlowGraph): Record<string, NodeProblem[]> {
  const result: Record<string, NodeProblem[]> = {}
  for (const node of graph.nodes) {
    const problems = nodeProblems(node, graph.edges)
    if (problems.length) result[node.id] = problems
  }
  return result
}

/** Server issues grouped by node id (issues without a node are under `''`). */
export function issuesByNode(issues: readonly FlowIssue[]): Record<string, FlowIssue[]> {
  const result: Record<string, FlowIssue[]> = {}
  for (const issue of issues) {
    const key = issue.node_id ?? ''
    ;(result[key] ??= []).push(issue)
  }
  return result
}

/** Errors first, then warnings, keeping the server's order within each. */
export function sortIssues(issues: readonly FlowIssue[]): FlowIssue[] {
  return [...issues.filter((issue) => issue.severity === 'error'), ...issues.filter((issue) => issue.severity !== 'error')]
}
