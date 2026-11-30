import { Copy, Trash2, X } from 'lucide-react'
import { useMemo } from 'react'
import { Button } from '../../../../../components/app'
import type { FlowGraph, FlowIssue } from '../api'
import type { NodeProblem } from './checks'
import type { EditorNode } from './convert'
import { NodeForm } from './forms/NodeForm'
import { nodeTypeInfo, type NodeConfig } from './nodeTypes'
import { allVariables, variablesBefore } from './variables'

type InspectorProps = {
  node: EditorNode | null
  graph: FlowGraph
  flowId: string
  readOnly: boolean
  problems: NodeProblem[]
  issues: FlowIssue[]
  onChange: (id: string, config: NodeConfig) => void
  onDuplicate: (id: string) => void
  onDelete: (id: string) => void
  onClose: () => void
}

export function Inspector({ node, graph, flowId, readOnly, problems, issues, onChange, onDuplicate, onDelete, onClose }: InspectorProps) {
  const nodeId = node?.id ?? ''
  const variables = useMemo(() => (nodeId ? variablesBefore(graph, nodeId) : []), [graph, nodeId])
  const flowVariables = useMemo(() => allVariables(graph), [graph])

  if (!node) {
    return (
      <aside aria-label="Step settings" className="flex h-full flex-col gap-2 p-5 text-sm text-muted">
        <h2 className="font-display text-base font-semibold text-ink">Step settings</h2>
        <p>Select a step on the canvas to edit it.</p>
        {!readOnly && <p>Add steps from the list on the left: drag one onto the canvas, or click it to add it below the selected step.</p>}
      </aside>
    )
  }

  const info = nodeTypeInfo[node.data.nodeType]
  const Icon = info.icon
  const isStart = node.data.nodeType === 'start'
  const serverIssues = issues
  const serverMessages = new Set(issues.map((issue) => issue.message))
  const unconnected = problems.filter((problem) => problem.kind === 'handle' && !serverMessages.has(problem.message))

  return (
    <aside aria-label="Step settings" className="flex h-full min-h-0 flex-col">
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="grid size-8 shrink-0 place-items-center rounded-md bg-accent-soft text-accent-2">
            <Icon className="size-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 className="truncate font-display text-base font-semibold text-ink">{info.label}</h2>
            <p className="truncate font-mono text-[12px] text-muted">{node.id}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center">
          {!readOnly && !isStart && (
            <>
              <Button variant="ghost" size="icon-sm" aria-label="Duplicate step" icon={<Copy className="size-4" aria-hidden="true" />} onClick={() => onDuplicate(node.id)} />
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Delete step"
                className="text-signal"
                icon={<Trash2 className="size-4" aria-hidden="true" />}
                onClick={() => onDelete(node.id)}
              />
            </>
          )}
          <Button variant="ghost" size="icon-sm" aria-label="Close step settings" icon={<X className="size-4" aria-hidden="true" />} onClick={onClose} />
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {(serverIssues.length > 0 || unconnected.length > 0) && (
          <ul className="mb-4 flex flex-col gap-1.5" aria-label="Problems with this step">
            {serverIssues.map((issue, index) => (
              <li
                key={`${issue.code}-${index}`}
                className={
                  issue.severity === 'error'
                    ? 'rounded-md bg-signal-soft/70 px-2.5 py-1.5 text-[13px] text-signal'
                    : 'rounded-md bg-amber-soft/70 px-2.5 py-1.5 text-[13px] text-amber'
                }
              >
                {issue.message}
              </li>
            ))}
            {unconnected.map((problem) => (
              <li key={problem.message} className="rounded-md bg-amber-soft/70 px-2.5 py-1.5 text-[13px] text-amber">
                {problem.message}
              </li>
            ))}
          </ul>
        )}
        <NodeForm
          key={node.id}
          type={node.data.nodeType}
          config={node.data.config}
          readOnly={readOnly}
          variables={variables}
          flowVariables={flowVariables}
          flowId={flowId}
          onChange={(config) => onChange(node.id, config)}
        />
      </div>
    </aside>
  )
}
