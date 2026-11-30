import { Handle, Position, type NodeProps } from '@xyflow/react'
import { CircleAlert, TriangleAlert } from 'lucide-react'
import { memo } from 'react'
import { cn } from '../../../../../lib/cn'
import type { EditorNode } from './convert'
import { useEditorContext } from './editorContext'
import { NODE_WIDTH } from './layout'
import { handleLabel, nodeTypeInfo, visibleHandles } from './nodeTypes'
import { nodeSummary } from './summary'

const EMPTY: ReadonlySet<string> = new Set()

function FlowNodeCardImpl({ id, data, selected }: NodeProps<EditorNode>) {
  const { problems, issues, connected, readOnly } = useEditorContext()
  const info = nodeTypeInfo[data.nodeType]
  const Icon = info.icon
  const shape = { type: data.nodeType, config: data.config }
  const used = connected[id] ?? EMPTY
  const outputs = visibleHandles(shape, used)
  const nodeProblems = problems[id] ?? []
  const nodeIssues = issues[id] ?? []
  const hasError = nodeIssues.some((issue) => issue.severity === 'error')
  const hasWarning = !hasError && nodeIssues.length > 0
  const unconnected = new Set(nodeProblems.flatMap((problem) => (problem.kind === 'handle' ? [problem.handle] : [])))
  const configProblem = nodeProblems.find((problem) => problem.kind === 'config')
  const summary = nodeSummary(data.nodeType, data.config)
  const single = outputs.length === 1 && outputs[0] === 'next'
  const isStart = data.nodeType === 'start'

  return (
    <div
      style={{ width: NODE_WIDTH }}
      data-testid={`flow-node-${id}`}
      data-error={hasError || undefined}
      className={cn(
        'rounded-xl border bg-card text-left shadow-[0_1px_0_rgba(16,39,31,0.06)] transition-shadow',
        hasError ? 'border-signal ring-2 ring-signal/40' : hasWarning ? 'border-amber/60' : 'border-line',
        selected && !hasError && 'border-accent ring-2 ring-accent/30',
        selected && hasError && 'ring-4',
      )}
    >
      {!isStart && <Handle type="target" position={Position.Top} isConnectable={!readOnly} className="flow-handle flow-handle-target" />}
      <div className="flex items-center gap-2 border-b border-line-2 px-3 py-2">
        <span className={cn('grid size-6 shrink-0 place-items-center rounded-md', isStart ? 'bg-ink text-paper' : 'bg-accent-soft text-accent-2')}>
          <Icon className="size-3.5" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1 truncate font-mono text-[12px] uppercase tracking-[0.08em] text-ink-2">{info.label}</span>
        {hasError && <CircleAlert className="size-4 shrink-0 text-signal" aria-label="Has errors" />}
        {!hasError && (configProblem || unconnected.size > 0) && <TriangleAlert className="size-4 shrink-0 text-amber" aria-label="Needs attention" />}
      </div>
      <div className="px-3 py-2">
        {summary ? (
          <p className="line-clamp-3 break-words text-[13px] leading-snug text-ink">{summary}</p>
        ) : (
          <p className="text-[13px] italic text-muted">Not set up yet</p>
        )}
        {configProblem && <p className="mt-1 text-[12px] leading-snug text-amber">{configProblem.message}</p>}
      </div>
      {!single && outputs.length > 0 && (
        <ul className="flex flex-col border-t border-line-2 py-1" aria-label="Paths">
          {outputs.map((handle) => (
            <li key={handle} className="relative flex min-h-7 items-center justify-end gap-1.5 px-3 text-[12px]">
              <span className={cn('truncate', unconnected.has(handle) ? 'text-amber' : 'text-ink-2')}>{handleLabel(shape, handle)}</span>
              <Handle
                id={handle}
                type="source"
                position={Position.Right}
                isConnectable={!readOnly}
                className={cn('flow-handle', unconnected.has(handle) && 'flow-handle-missing')}
                aria-label={`${handleLabel(shape, handle)} output`}
              />
            </li>
          ))}
        </ul>
      )}
      {single && (
        <Handle
          id="next"
          type="source"
          position={Position.Bottom}
          isConnectable={!readOnly}
          className={cn('flow-handle', unconnected.has('next') && 'flow-handle-missing')}
          aria-label="Next output"
        />
      )}
    </div>
  )
}

export const FlowNodeCard = memo(FlowNodeCardImpl)
