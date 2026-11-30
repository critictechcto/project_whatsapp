import { applyEdgeChanges, applyNodeChanges, useReactFlow, type Connection, type EdgeChange, type NodeChange } from '@xyflow/react'
import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { buttonClasses } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { flowRequests, type Flow, type FlowNodeType } from '../api'
import { Canvas } from './Canvas'
import { clientChecks, issuesByNode } from './checks'
import { connectEdges, connectedHandles, flowToGraph, graphToFlow, START_TYPE, type EditorEdge, type EditorNode } from './convert'
import { EditorContext, type EditorContextValue } from './editorContext'
import {
  addNode,
  clearSelection,
  copySelection,
  duplicateNode,
  moveSelected,
  pasteNodes,
  removeNodes,
  selectAll,
  selectOnly,
  tidy,
  updateNodeConfig,
  withStart,
  type Clipboard,
} from './graphOps'
import { Inspector } from './Inspector'
import { IssuesPanel } from './IssuesPanel'
import { estimateNodeHeight, GRID, NODE_WIDTH } from './layout'
import { nodeTypeInfo, type NodeConfig } from './nodeTypes'
import { Palette } from './Palette'
import { PhoneNotice } from './PhoneNotice'
import type { ShortcutAction } from './shortcuts'
import { ShortcutsDialog } from './ShortcutsDialog'
import { TestDialog } from './TestDialog'
import { TopBar } from './TopBar'
import { useAutosave } from './useAutosave'
import { useEditorShortcuts } from './useEditorShortcuts'
import { useFlowActions, useSetFlow } from './useFlowActions'
import { useHistoryState } from './useHistoryState'
import { VersionsDialog } from './VersionsDialog'

type EditorGraph = { nodes: EditorNode[]; edges: EditorEdge[] }

/** Screen pixels the canvas moves per arrow key press (Shift moves 4×). */
const PAN_STEP = 80
const ZOOM_DURATION = 200

/** Copied steps, kept across flows so they can be pasted into another flow. */
let clipboard: Clipboard | null = null

function editorGraph(flow: Flow): EditorGraph {
  return withStart(graphToFlow(flow.draft_graph))
}

function graphJson({ nodes, edges }: EditorGraph): string {
  return JSON.stringify(flowToGraph(nodes, edges))
}

export function FlowEditor({ flow }: { flow: Flow }) {
  const { workspaceId, can } = useWorkspace()
  const readOnly = !can('admin')
  const { setCenter, getZoom, fitView, zoomIn, zoomOut, zoomTo, getViewport, setViewport, screenToFlowPosition } = useReactFlow()
  const setFlow = useSetFlow()
  const history = useHistoryState<EditorGraph>(() => editorGraph(flow))
  const graph = history.state
  const [dialog, setDialog] = useState<'versions' | 'test' | 'shortcuts' | null>(null)
  const regionRef = useRef<HTMLDivElement>(null)
  const pointer = useRef<{ x: number; y: number } | null>(null)
  const pasteCount = useRef(0)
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

  const fitAll = () => void fitView({ padding: 0.2, maxZoom: 1, duration: 300 })
  const fitSoon = () => window.requestAnimationFrame(fitAll)

  const actions = useFlowActions({
    flow,
    flush: autosave.flush,
    onRestored: (next) => {
      const restored = editorGraph(next)
      autosave.reset(graphJson(restored))
      history.reset(restored)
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
    const startIds = new Set(graph.nodes.filter((node) => node.data.nodeType === START_TYPE).map((node) => node.id))
    const allowed = changes.filter((change) => !(change.type === 'remove' && startIds.has(change.id)))
    if (!allowed.length) return
    const removed = new Set(allowed.flatMap((change) => (change.type === 'remove' ? [change.id] : [])))
    const update = (current: EditorGraph): EditorGraph => {
      const nodes = applyNodeChanges(allowed, current.nodes)
      const edges = removed.size ? current.edges.filter((edge) => !removed.has(edge.source) && !removed.has(edge.target)) : current.edges
      return { nodes, edges }
    }
    if (allowed.some((change) => change.type === 'remove' || change.type === 'add' || change.type === 'replace')) history.commit(update)
    else if (allowed.some((change) => change.type === 'position' && change.position)) history.commit(update, 'move')
    else history.set(update)
  }

  const onEdgesChange = (changes: EdgeChange<EditorEdge>[]) => {
    const update = (current: EditorGraph) => ({ ...current, edges: applyEdgeChanges(changes, current.edges) })
    if (changes.some((change) => change.type === 'remove' || change.type === 'add' || change.type === 'replace')) history.commit(update)
    else history.set(update)
  }

  const onConnect = (connection: Connection) => history.commit((current) => ({ ...current, edges: connectEdges(current.edges, current.nodes, connection) }))

  const add = (type: FlowNodeType, options: { position?: { x: number; y: number }; after?: string | null }) => {
    if (readOnly) return
    let created: EditorNode | undefined
    history.commit((current) => {
      const next = addNode(current, type, options)
      created = next.nodes.find((item) => item.id === next.id)
      return { nodes: next.nodes, edges: next.edges }
    })
    const node = created
    if (node && !options.position) window.requestAnimationFrame(() => centreOn(node))
  }

  const onConfigChange = (id: string, config: NodeConfig) =>
    history.commit((current) => {
      const next = updateNodeConfig(current, id, config)
      return next.nodes === current.nodes && next.edges === current.edges ? current : next
    }, `config:${id}`)

  const select = (id: string) => {
    const node = graph.nodes.find((item) => item.id === id)
    history.set((current) => ({ nodes: selectOnly(current.nodes, id), edges: current.edges }))
    if (node) centreOn(node)
  }

  const duplicate = (id: string) =>
    history.commit((current) => {
      const next = duplicateNode(current, id)
      return next.id ? { nodes: next.nodes, edges: next.edges } : current
    })

  const doTidy = () => {
    history.commit((current) => tidy(current))
    fitSoon()
  }

  const paste = (clip: Clipboard, placement: { at?: { x: number; y: number }; offset?: number }) =>
    history.commit((current) => {
      const next = pasteNodes(current, clip, placement)
      return next.ids.length ? { nodes: next.nodes, edges: next.edges } : current
    })

  const runShortcut = (action: ShortcutAction): boolean => {
    switch (action) {
      case 'undo':
        if (!readOnly) history.undo()
        return true
      case 'redo':
        if (!readOnly) history.redo()
        return true
      case 'copy': {
        const clip = copySelection(graph)
        if (!clip) return false
        clipboard = clip
        pasteCount.current = 0
        return true
      }
      case 'cut': {
        const clip = readOnly ? null : copySelection(graph)
        if (!clip) return false
        clipboard = clip
        pasteCount.current = 0
        history.commit((current) => removeNodes(current, clip.nodes.map((node) => node.id)))
        return true
      }
      case 'paste': {
        if (readOnly || !clipboard) return false
        if (pointer.current) {
          paste(clipboard, { at: screenToFlowPosition(pointer.current) })
        } else {
          pasteCount.current += 1
          paste(clipboard, { offset: 40 * pasteCount.current })
        }
        return true
      }
      case 'duplicate': {
        const clip = readOnly ? null : copySelection(graph)
        if (clip) paste(clip, { offset: 40 })
        return true
      }
      case 'selectAll':
        history.set(selectAll)
        return true
      case 'deselect':
        if (!graph.nodes.some((node) => node.selected) && !graph.edges.some((edge) => edge.selected)) return false
        history.set(clearSelection)
        return true
      case 'save':
        if (!readOnly) void autosave.flush()
        return true
      case 'validate':
        if (readOnly) return false
        void actions.validate()
        return true
      case 'tidy':
        if (readOnly) return false
        doTidy()
        return true
      case 'zoomIn':
        void zoomIn({ duration: ZOOM_DURATION })
        return true
      case 'zoomOut':
        void zoomOut({ duration: ZOOM_DURATION })
        return true
      case 'zoomReset':
        void zoomTo(1, { duration: ZOOM_DURATION })
        return true
      case 'fitView':
        fitAll()
        return true
      case 'zoomSelection':
        if (selected.length) void fitView({ nodes: selected.map((node) => ({ id: node.id })), padding: 0.4, maxZoom: 1.25, duration: 300 })
        else fitAll()
        return true
      case 'help':
        setDialog('shortcuts')
        return true
    }
  }

  const runArrow = ({ dx, dy }: { dx: number; dy: number }): boolean => {
    if (!readOnly && selected.length) {
      history.commit((current) => moveSelected(current, dx * GRID, dy * GRID), 'move')
      return true
    }
    const viewport = getViewport()
    void setViewport({ x: viewport.x - dx * PAN_STEP, y: viewport.y - dy * PAN_STEP, zoom: viewport.zoom }, { duration: 120 })
    return true
  }

  useEditorShortcuts({ regionRef, enabled: dialog === null, onAction: runShortcut, onArrow: runArrow })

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
      <div ref={regionRef} role="region" aria-label="Flow editor" className="hidden h-full min-h-0 flex-col md:flex">
        <TopBar
          flow={flow}
          backTo={backTo}
          readOnly={readOnly}
          saveStatus={autosave.status}
          busy={actions.busy}
          onRename={actions.rename}
          onRetrySave={() => void autosave.flush()}
          onTidy={doTidy}
          onValidate={() => void actions.validate()}
          onPublish={() => void actions.publish()}
          onToggleActive={() => void actions.toggleActive()}
          onVersions={() => setDialog('versions')}
          onTest={() => setDialog('test')}
          onShortcuts={() => setDialog('shortcuts')}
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
                  onPointer={(point) => {
                    pointer.current = point
                  }}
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
                onDelete={(id) => history.commit((current) => removeNodes(current, [id]))}
                onClose={() => history.set((current) => ({ nodes: selectOnly(current.nodes, null), edges: current.edges }))}
              />
            </div>
          </div>
        </EditorContext.Provider>
      </div>
      <VersionsDialog open={dialog === 'versions'} onOpenChange={(open) => setDialog(open ? 'versions' : null)} flow={flow} readOnly={readOnly} onRestore={actions.restore} />
      {!readOnly && <TestDialog open={dialog === 'test'} onOpenChange={(open) => setDialog(open ? 'test' : null)} flow={flow} />}
      <ShortcutsDialog open={dialog === 'shortcuts'} onOpenChange={(open) => setDialog(open ? 'shortcuts' : null)} readOnly={readOnly} />
    </div>
  )
}
