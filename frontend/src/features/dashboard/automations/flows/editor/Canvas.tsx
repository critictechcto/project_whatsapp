import {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  useReactFlow,
  type Connection,
  type EdgeChange,
  type IsValidConnection,
  type NodeChange,
  type NodeTypes,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import './editor.css'
import type { DragEvent } from 'react'
import type { FlowNodeType } from '../api'
import { connectionProblem, type EditorEdge, type EditorNode } from './convert'
import { FlowNodeCard } from './FlowNodeCard'
import { GRID } from './layout'
import { isFlowNodeType } from './nodeTypes'
import { PALETTE_MIME } from './paletteDrag'

const nodeTypes: NodeTypes = { flow: FlowNodeCard }
const defaultEdgeOptions = { type: 'smoothstep', markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 } }
const deleteKeys = ['Backspace', 'Delete']
const snapGrid: [number, number] = [GRID, GRID]
const multiSelectKeys = ['Meta', 'Control']

type CanvasProps = {
  nodes: EditorNode[]
  edges: EditorEdge[]
  readOnly: boolean
  onNodesChange: (changes: NodeChange<EditorNode>[]) => void
  onEdgesChange: (changes: EdgeChange<EditorEdge>[]) => void
  onConnect: (connection: Connection) => void
  onDropType: (type: FlowNodeType, position: { x: number; y: number }) => void
  /** The pointer's screen position over the canvas, or null when it leaves (for paste). */
  onPointer?: (point: { x: number; y: number } | null) => void
}

export function Canvas({ nodes, edges, readOnly, onNodesChange, onEdgesChange, onConnect, onDropType, onPointer }: CanvasProps) {
  const { screenToFlowPosition } = useReactFlow()

  const isValidConnection: IsValidConnection<EditorEdge> = (connection) =>
    connection.source !== connection.target && connectionProblem(nodes, { source: connection.source, sourceHandle: connection.sourceHandle ?? null, target: connection.target }) === null

  const onDragOver = (event: DragEvent) => {
    if (readOnly || !event.dataTransfer.types.includes(PALETTE_MIME)) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
  }

  const onDrop = (event: DragEvent) => {
    if (readOnly) return
    const type = event.dataTransfer.getData(PALETTE_MIME)
    if (!isFlowNodeType(type) || type === 'start') return
    event.preventDefault()
    const point = screenToFlowPosition({ x: event.clientX, y: event.clientY })
    onDropType(type, { x: point.x - 132, y: point.y - 24 })
  }

  return (
    <div
      className="flow-canvas relative h-full min-h-0 w-full"
      onDragOver={onDragOver}
      onDrop={onDrop}
      onPointerMove={onPointer ? (event) => onPointer({ x: event.clientX, y: event.clientY }) : undefined}
      onPointerLeave={onPointer ? () => onPointer(null) : undefined}
    >
      <ReactFlow<EditorNode, EditorEdge>
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        defaultEdgeOptions={defaultEdgeOptions}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={readOnly ? undefined : onConnect}
        isValidConnection={isValidConnection}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        edgesReconnectable={false}
        deleteKeyCode={readOnly ? null : deleteKeys}
        snapToGrid
        snapGrid={snapGrid}
        panOnScroll
        selectionKeyCode="Shift"
        multiSelectionKeyCode={multiSelectKeys}
        fitView
        fitViewOptions={{ padding: 0.2, maxZoom: 1 }}
        minZoom={0.2}
        maxZoom={1.5}
        aria-label="Flow canvas"
      >
        <Background variant={BackgroundVariant.Dots} gap={16} size={1} color="var(--color-line)" />
        <Controls showInteractive={false} position="bottom-left" />
        <MiniMap position="bottom-right" pannable zoomable ariaLabel="Map of the flow" nodeStrokeWidth={2} className="hidden lg:block" />
      </ReactFlow>
    </div>
  )
}
