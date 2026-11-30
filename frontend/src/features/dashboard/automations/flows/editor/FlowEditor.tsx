import { applyEdgeChanges, applyNodeChanges, useReactFlow, type Connection, type EdgeChange, type NodeChange } from '@xyflow/react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { buttonClasses } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { flowRequests, type Flow, type FlowNodeType } from '../api'
import { Canvas } from './Canvas'
import { clientChecks, issuesByNode } from './checks'
import { connectEdges, connectedHandles, flowToGraph, graphToFlow, START_TYPE, type EditorEdge, type EditorNode } from './convert'
import { EditorContext, type EditorContextValue } from './editorContext'
import { addNode, duplicateNode, removeNodes, selectOnly, tidy, updateNodeConfig, withStart } from './graphOps'
import { Inspector } from './Inspector'
import { IssuesPanel } from './IssuesPanel'
import { estimateNodeHeight, NODE_WIDTH } from './layout'
import { nodeTypeInfo, type NodeConfig } from './nodeTypes'
import { Palette } from './Palette'
import { PhoneNotice } from './PhoneNotice'
import { TestDialog } from './TestDialog'
import { TopBar } from './TopBar'
import { useAutosave } from './useAutosave'
import { useFlowActions, useSetFlow } from './useFlowActions'
import { VersionsDialog } from './VersionsDialog'

type EditorGraph = { nodes: EditorNode[]; edges: EditorEdge[] }

function editorGraph(flow: Flow): EditorGraph {
  return withStart(graphToFlow(flow.draft_graph))
}

function graphJson({ nodes, edges }: EditorGraph): string {
  return JSON.stringify(flowToGraph(nodes, edges))
}

export function FlowEditor({ flow }: { flow: Flow }) {
  const { workspaceId, can } = useWorkspace()
  const readOnly = !can('admin')
  const { setCenter, getZoom, fitView } = useReactFlow()
  const setFlow = useSetFlow()
  const [graph, setGraph] = useState<EditorGraph>(() => editorGraph(flow))
  const [dialog, setDialog] = useState<'versions' | 'test' | null>(null)
  const backTo = `/app/w/${workspaceId}/automations/flows`

  const stored = useMemo(() => flowToGraph(graph.nodes, graph.edges), [graph])
  const json = useMemo(() => JSON.stringify(stored), [stored])

  const autosave = useAutosave(json, async (body) => {
    const next = await flowRequests.update(flow.id, {
      draft_graph: JSON.parse(body) as typeof stored,
      priority: flow.priority,
      session_timeout_minutes: flow.session_timeout_minutes,
    })
    setFlow(next)
  })

  const fitSoon = () => window.requestAnimationFrame(() => void fitView({ padding: 0.2, maxZoom: 1, duration: 300 }))

  const actions = useFlowActions({
    flow,
    flush: autosave.flush,
    onRestored: (next) => {
      const restored = editorGraph(next)
      autosave.reset(graphJson(restored))
      setGraph(restored)
      fitSoon()
    },
  })

  const context = useMemo<EditorContextValue>(() => {
    const connected: Record<string, ReadonlySet<string>> = {}
    for (const node of graph.nodes) connected[node.id] = connectedHandles(graph.edges, node.id)
    return { readOnly, problems: clientChecks(stored), issues: issuesByNode(actions.issues ?? []), connected }
  }, [graph, stored, readOnly, actions.issues])

  const selected = graph.nodes.filter((node) => node.selected)
  const selectedNode = selected.length === 1 ? selected[0] : null

  const centreOn = (node: EditorNode) => {
    const width = node.measured?.width ?? NODE_WIDTH
    const height = node.measured?.height ?? estimateNodeHeight({ type: node.data.nodeType, config: node.data.config })
    void setCenter(node.position.x + width / 2, node.position.y + height / 2, { zoom: Math.max(getZoom(), 0.9), duration: 300 })
  }

  const onNodesChange = (changes: NodeChange<EditorNode>[]) => {
    setGraph((current) => {
      const startIds = new Set(current.nodes.filter((node) => node.data.nodeType === START_TYPE).map((node) => node.id))
      const allowed = changes.filter((change) => !(change.type === 'remove' && startIds.has(change.id)))
      const removed = new Set(allowed.flatMap((change) => (change.type === 'remove' ? [change.id] : [])))
      const nodes = applyNodeChanges(allowed, current.nodes)
      const edges = removed.size ? current.edges.filter((edge) => !removed.has(edge.source) && !removed.has(edge.target)) : current.edges
      return { nodes, edges }
    })
  }

  const onEdgesChange = (changes: EdgeChange<EditorEdge>[]) => setGraph((current) => ({ ...current, edges: applyEdgeChanges(changes, current.edges) }))
  const onConnect = (connection: Connection) => setGraph((current) => ({ ...current, edges: connectEdges(current.edges, current.nodes, connection) }))

  const add = (type: FlowNodeType, options: { position?: { x: number; y: number }; after?: string | null }) => {
    if (readOnly) return
    const next = addNode(graph, type, options)
    setGraph({ nodes: next.nodes, edges: next.edges })
    const node = next.nodes.find((item) => item.id === next.id)
    if (node && !options.position) window.requestAnimationFrame(() => centreOn(node))
  }

  const onConfigChange = (id: string, config: NodeConfig) =>
    setGraph((current) => {
      const next = updateNodeConfig(current, id, config)
      return next.nodes === current.nodes && next.edges === current.edges ? current : next
    })

  const select = (id: string) => {
    const node = graph.nodes.find((item) => item.id === id)
    setGraph((current) => ({ nodes: selectOnly(current.nodes, id), edges: current.edges }))
    if (node) centreOn(node)
  }

  const duplicate = (id: string) => {
    const next = duplicateNode(graph, id)
    if (!next.id) return
    setGraph({ nodes: next.nodes, edges: next.edges })
  }

  const nodeLabel = (id: string) => {
    const node = graph.nodes.find((item) => item.id === id)
    return node ? `${nodeTypeInfo[node.data.nodeType].label} · ${node.id}` : null
  }

  const gateNotice = actions.gated && (
    <Notice
      tone="warning"
      title="Chatbot flows aren't in your plan"
      action={
        <Link to={`/app/w/${workspaceId}/billing`} className={buttonClasses('secondary', 'sm')}>
          View plans
        </Link>
      }
    >
      Upgrade to publish and run this flow. Your draft is saved.
    </Notice>
  )

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="md:hidden">
        {gateNotice && <div className="px-4 pt-4">{gateNotice}</div>}
        <PhoneNotice
          flow={flow}
          backTo={backTo}
          readOnly={readOnly}
          busy={actions.busy}
          onPublish={() => void actions.publish()}
          onToggleActive={() => void actions.toggleActive()}
          issues={actions.issues}
        />
      </div>
      <div role="region" aria-label="Flow editor" className="hidden h-full min-h-0 flex-col md:flex">
        <TopBar
          flow={flow}
          backTo={backTo}
          readOnly={readOnly}
          saveStatus={autosave.status}
          busy={actions.busy}
          onRename={actions.rename}
          onRetrySave={() => void autosave.flush()}
          onTidy={() => {
            setGraph((current) => tidy(current))
            fitSoon()
          }}
          onValidate={() => void actions.validate()}
          onPublish={() => void actions.publish()}
          onToggleActive={() => void actions.toggleActive()}
          onVersions={() => setDialog('versions')}
          onTest={() => setDialog('test')}
        />
        {gateNotice && <div className="border-b border-line bg-card px-3 py-2">{gateNotice}</div>}
        <EditorContext.Provider value={context}>
          <div className="flex min-h-0 flex-1">
            {!readOnly && (
              <div className="w-56 shrink-0 border-r border-line bg-card lg:w-60">
                <Palette hasSelection={Boolean(selectedNode)} onAdd={(type) => add(type, { after: selectedNode?.id ?? null })} />
              </div>
            )}
            <div className="flex min-w-0 flex-1 flex-col">
              <div className="min-h-0 flex-1">
                <Canvas
                  nodes={graph.nodes}
                  edges={graph.edges}
                  readOnly={readOnly}
                  onNodesChange={onNodesChange}
                  onEdgesChange={onEdgesChange}
                  onConnect={onConnect}
                  onDropType={(type, position) => add(type, { position })}
                />
              </div>
              {actions.issuesOpen && actions.issues && (
                <IssuesPanel issues={actions.issues} nodeLabel={nodeLabel} onSelect={select} onClose={() => actions.setIssuesOpen(false)} />
              )}
            </div>
            <div className="w-80 shrink-0 border-l border-line bg-card lg:w-[22rem]">
              <Inspector
                node={selectedNode}
                graph={stored}
                flowId={flow.id}
                readOnly={readOnly}
                problems={selectedNode ? (context.problems[selectedNode.id] ?? []) : []}
                issues={selectedNode ? (context.issues[selectedNode.id] ?? []) : []}
                onChange={onConfigChange}
                onDuplicate={duplicate}
                onDelete={(id) => setGraph((current) => removeNodes(current, [id]))}
                onClose={() => setGraph((current) => ({ nodes: selectOnly(current.nodes, null), edges: current.edges }))}
              />
            </div>
          </div>
        </EditorContext.Provider>
      </div>
      <VersionsDialog open={dialog === 'versions'} onOpenChange={(open) => setDialog(open ? 'versions' : null)} flow={flow} readOnly={readOnly} onRestore={actions.restore} />
      {!readOnly && <TestDialog open={dialog === 'test'} onOpenChange={(open) => setDialog(open ? 'test' : null)} flow={flow} />}
    </div>
  )
}
