import { describe, expect, it } from 'vitest'
import type { FlowGraph, FlowNodeType } from '../api'
import { clientChecks, issuesByNode, nodeProblems, sortIssues } from './checks'
import { connectEdges, connectedHandles, connectionProblem, flowToGraph, graphToFlow, pruneEdges } from './convert'
import { addNode, clearSelection, copySelection, duplicateNode, moveSelected, pasteNodes, removeNodes, selectAll, tidy, updateNodeConfig, withStart } from './graphOps'
import { isValidId, nextEdgeId, nextId, nextNodeId, nextOptionId } from './ids'
import { layoutPositions, NODE_WIDTH } from './layout'
import { defaultConfig, handleLabel, handles, nodeTypes, paletteTypes, requiredHandles, visibleHandles } from './nodeTypes'
import { nodeSummary, waitLabel } from './summary'
import { allVariables, insertPlaceholder, placeholders, upstreamNodeIds, variablesBefore } from './variables'

function node(id: string, type: FlowNodeType, config: Record<string, unknown> = defaultConfig(type), position = { x: 0, y: 0 }) {
  return { id, type, position, config }
}
function edge(id: string, source: string, source_handle: string, target: string) {
  return { id, source, source_handle, target }
}

const buttons = { text: 'Pick one', buttons: [{ id: 'b1', title: 'Menu' }, { id: 'b2', title: 'Prices' }], no_reply_minutes: null }

describe('handles', () => {
  it('mirrors the server spec per type', () => {
    expect(handles({ type: 'start' })).toEqual(['next'])
    expect(handles({ type: 'send_message' })).toEqual(['next'])
    expect(handles({ type: 'send_buttons', config: buttons })).toEqual(['button:b1', 'button:b2', 'other', 'no_reply'])
    expect(handles({ type: 'send_list', config: { rows: [{ id: 'r1', title: 'A' }] } })).toEqual(['row:r1', 'other', 'no_reply'])
    expect(handles({ type: 'ask_question' })).toEqual(['answered', 'invalid', 'timeout'])
    expect(handles({ type: 'condition' })).toEqual(['yes', 'no'])
    expect(handles({ type: 'opt_in_request' })).toEqual(['yes', 'no', 'no_reply'])
    expect(handles({ type: 'send_template' })).toEqual(['next', 'failed'])
    for (const type of ['handover', 'send_store', 'go_to_flow', 'end'] as const) expect(handles({ type })).toEqual([])
  })

  it('marks the required ones (opt-in answers are optional)', () => {
    expect(requiredHandles({ type: 'send_buttons', config: buttons })).toEqual(['button:b1', 'button:b2'])
    expect(requiredHandles({ type: 'ask_question' })).toEqual(['answered'])
    expect(requiredHandles({ type: 'condition' })).toEqual(['yes', 'no'])
    expect(requiredHandles({ type: 'opt_in_request' })).toEqual([])
    expect(requiredHandles({ type: 'send_template' })).toEqual(['next'])
  })

  it('shows timer outputs only with a timer or an edge', () => {
    expect(visibleHandles({ type: 'send_buttons', config: buttons })).not.toContain('no_reply')
    expect(visibleHandles({ type: 'send_buttons', config: { ...buttons, no_reply_minutes: 30 } })).toContain('no_reply')
    expect(visibleHandles({ type: 'ask_question', config: {} }, new Set(['timeout']))).toContain('timeout')
  })

  it('labels outputs by button title or role', () => {
    expect(handleLabel({ type: 'send_buttons', config: buttons }, 'button:b2')).toBe('Prices')
    expect(handleLabel({ type: 'send_buttons', config: { buttons: [{ id: 'b1', title: '' }] } }, 'button:b1')).toBe('Untitled button')
    expect(handleLabel({ type: 'ask_question' }, 'invalid')).toBe('Invalid answer')
  })

  it('offers every type but start in the palette', () => {
    expect(paletteTypes).not.toContain('start')
    expect(paletteTypes).toHaveLength(nodeTypes.length - 1)
  })
})

describe('ids', () => {
  it('takes the lowest free number and stays valid', () => {
    expect(nextNodeId('send_message', [{ id: 'send_message_1' }, { id: 'send_message_3' }])).toBe('send_message_2')
    expect(nextEdgeId([{ id: 'e1' }, { id: 'e2' }])).toBe('e3')
    expect(nextOptionId('button', [{ id: 'b1' }])).toBe('b2')
    expect(nextOptionId('row', [])).toBe('r1')
    const long = nextId('x'.repeat(60), [])
    expect(long).toHaveLength(40)
    expect(isValidId(long)).toBe(true)
    expect(isValidId(nextId('bad id!', []))).toBe(true)
    expect(isValidId('has space')).toBe(false)
  })
})

describe('convert', () => {
  const graph: FlowGraph = {
    nodes: [node('start', 'start', defaultConfig('start'), { x: 0.4, y: 10.6 }), node('ask', 'ask_question')],
    edges: [edge('e1', 'start', 'next', 'ask')],
  }

  it('round-trips a graph, rounding positions and dropping editor state', () => {
    const { nodes, edges } = graphToFlow(graph)
    expect(nodes[0]).toMatchObject({ id: 'start', type: 'flow', deletable: false, data: { nodeType: 'start' } })
    expect(edges[0]).toEqual({ id: 'e1', source: 'start', sourceHandle: 'next', target: 'ask' })
    const back = flowToGraph(
      nodes.map((item) => ({ ...item, selected: true, measured: { width: 1, height: 2 } })),
      edges,
    )
    expect(back.nodes[0].position).toEqual({ x: 0, y: 11 })
    expect(back.nodes[0]).not.toHaveProperty('selected')
    expect(back.edges).toEqual(graph.edges)
  })

  it('rejects edges into start and from unknown handles', () => {
    const { nodes } = graphToFlow(graph)
    expect(connectionProblem(nodes, { source: 'ask', sourceHandle: 'answered', target: 'start' })).toMatch(/Start/)
    expect(connectionProblem(nodes, { source: 'ask', sourceHandle: 'next', target: 'ask' })).toMatch(/outputs/)
    expect(connectionProblem(nodes, { source: 'start', sourceHandle: 'next', target: 'ask' })).toBeNull()
  })

  it('keeps one edge per output: a new connection replaces the old one', () => {
    const { nodes, edges } = graphToFlow({ ...graph, nodes: [...graph.nodes, node('end', 'end')] })
    const next = connectEdges(edges, nodes, { source: 'start', sourceHandle: 'next', target: 'end' })
    expect(next).toHaveLength(1)
    expect(next[0]).toMatchObject({ source: 'start', sourceHandle: 'next', target: 'end', id: 'e2' })
    expect(connectedHandles(next, 'start')).toEqual(new Set(['next']))
  })

  it('prunes edges whose output or node is gone', () => {
    const { nodes } = graphToFlow({ nodes: [node('btn', 'send_buttons', buttons), node('end', 'end')], edges: [] })
    const edges = [
      { id: 'e1', source: 'btn', sourceHandle: 'button:b1', target: 'end' },
      { id: 'e2', source: 'btn', sourceHandle: 'button:b9', target: 'end' },
      { id: 'e3', source: 'btn', sourceHandle: 'other', target: 'gone' },
      { id: 'e4', source: 'btn', sourceHandle: 'button:b1', target: 'end' },
    ]
    expect(pruneEdges(edges, nodes).map((item) => item.id)).toEqual(['e1'])
  })
})

describe('graph operations', () => {
  const base = graphToFlow({ nodes: [node('start', 'start')], edges: [] })

  it('adds a step to the right of the selected one and connects its free output', () => {
    const added = addNode(base, 'send_message', { after: 'start' })
    expect(added.id).toBe('send_message_1')
    const created = added.nodes.find((item) => item.id === added.id)
    expect(created?.selected).toBe(true)
    expect(created?.position.x).toBeGreaterThanOrEqual(NODE_WIDTH)
    expect(created?.position.y).toBe(0)
    expect(added.edges).toEqual([{ id: 'e1', source: 'start', sourceHandle: 'next', target: 'send_message_1' }])
  })

  it('never duplicates or deletes start', () => {
    expect(duplicateNode(base, 'start').id).toBeNull()
    expect(removeNodes(base, ['start']).nodes).toHaveLength(1)
    const added = addNode(base, 'end', { after: 'start' })
    const removed = removeNodes(added, [added.id])
    expect(removed.nodes.map((item) => item.id)).toEqual(['start'])
    expect(removed.edges).toEqual([])
  })

  it('duplicates a step with a copy of its config', () => {
    const added = addNode(base, 'send_buttons', { position: { x: 10, y: 20 } })
    const copy = duplicateNode(added, added.id)
    expect(copy.id).toBe('send_buttons_2')
    const [original, clone] = copy.nodes.slice(-2)
    expect(clone.position).toEqual({ x: 50, y: 60 })
    expect(clone.data.config).toEqual(original.data.config)
    expect(clone.data.config).not.toBe(original.data.config)
  })

  it('updates a config, dropping edges from removed buttons, and ignores no-op updates', () => {
    const graph = graphToFlow({ nodes: [node('btn', 'send_buttons', buttons), node('end', 'end')], edges: [edge('e1', 'btn', 'button:b2', 'end')] })
    expect(updateNodeConfig(graph, 'btn', { ...buttons })).toEqual(graph)
    expect(updateNodeConfig(graph, 'btn', { ...buttons }).nodes).toBe(graph.nodes)
    const next = updateNodeConfig(graph, 'btn', { ...buttons, buttons: [{ id: 'b1', title: 'Menu' }] })
    expect(next.edges).toEqual([])
  })

  it('adds a missing start step', () => {
    expect(withStart(graphToFlow({ nodes: [], edges: [] })).nodes[0]).toMatchObject({ id: 'start', deletable: false })
    expect(withStart(base).nodes).toHaveLength(1)
  })

  it('stacks a new step below one already to the right, instead of on top of it', () => {
    const first = addNode(base, 'send_message', { after: 'start' })
    const second = addNode({ nodes: first.nodes, edges: first.edges }, 'end', { after: 'start' })
    const [a, b] = [first.id, second.id].map((id) => second.nodes.find((item) => item.id === id)!)
    expect(b.position.x).toBe(a.position.x)
    expect(b.position.y).toBeGreaterThan(a.position.y + 90)
  })

  it('copies and pastes steps with new ids and their inner connections', () => {
    const graph = graphToFlow({
      nodes: [node('start', 'start'), node('a', 'send_message', { text: 'Hi' }, { x: 300, y: 0 }), node('b', 'end', {}, { x: 600, y: 0 })],
      edges: [edge('e1', 'start', 'next', 'a'), edge('e2', 'a', 'next', 'b')],
    })
    const picked = { nodes: graph.nodes.map((item) => ({ ...item, selected: true })), edges: graph.edges }
    const clip = copySelection(picked)!
    // Start is never copied, nor the edge into it from outside the copy.
    expect(clip.nodes.map((item) => item.id)).toEqual(['a', 'b'])
    expect(clip.edges.map((item) => item.id)).toEqual(['e2'])

    const pasted = pasteNodes(graph, clip, { at: { x: 1000, y: 500 } })
    expect(pasted.ids).toEqual(['send_message_1', 'end_1'])
    const copyA = pasted.nodes.find((item) => item.id === 'send_message_1')!
    expect(copyA.position).toEqual({ x: 1000, y: 500 })
    expect(copyA.data.config).toEqual({ text: 'Hi' })
    expect(copyA.data.config).not.toBe(clip.nodes[0].data.config)
    expect(pasted.nodes.filter((item) => item.selected).map((item) => item.id)).toEqual(['send_message_1', 'end_1'])
    expect(pasted.edges.at(-1)).toMatchObject({ source: 'send_message_1', sourceHandle: 'next', target: 'end_1' })
    expect(pasteNodes(graph, clip).nodes.find((item) => item.id === 'end_1')?.position).toEqual({ x: 640, y: 40 })
    expect(copySelection(graph)).toBeNull()
  })

  it('moves, selects and clears the selection', () => {
    const graph = graphToFlow({ nodes: [node('start', 'start'), node('a', 'end', {}, { x: 300, y: 10 })], edges: [] })
    expect(moveSelected(graph, 16, 0)).toEqual(graph)
    const all = selectAll(graph)
    expect(all.nodes.every((item) => item.selected)).toBe(true)
    const moved = moveSelected(all, 16, -32)
    expect(moved.nodes.map((item) => item.position)).toEqual([{ x: 16, y: -32 }, { x: 316, y: -22 }])
    expect(clearSelection(moved).nodes.some((item) => item.selected)).toBe(false)
  })

  it('tidies left to right with start anchored', () => {
    const graph = graphToFlow({
      nodes: [node('start', 'start', defaultConfig('start'), { x: 100, y: 50 }), node('a', 'send_message', {}, { x: 900, y: -400 })],
      edges: [edge('e1', 'start', 'next', 'a')],
    })
    const tidied = tidy(graph)
    expect(tidied.nodes[0].position).toEqual({ x: 100, y: 50 })
    expect(tidied.nodes[1].position.x).toBeGreaterThan(100 + NODE_WIDTH)
    expect(tidied.nodes[1].position.y).toBeCloseTo(50)
  })
})

describe('layout', () => {
  it('puts each step to the right of the one before it', () => {
    const positions = layoutPositions(
      [{ id: 'a' }, { id: 'b' }, { id: 'c' }],
      [
        { source: 'a', target: 'b', sourceHandle: 'yes' },
        { source: 'a', target: 'c', sourceHandle: 'no' },
        { source: 'a', target: 'c', sourceHandle: 'other' },
        { source: 'c', target: 'c', sourceHandle: 'loop' },
      ],
    )
    expect(positions.b.x).toBeGreaterThan(positions.a.x + NODE_WIDTH)
    expect(positions.c.x).toBeGreaterThan(positions.a.x + NODE_WIDTH)
    expect(Math.abs(positions.b.y - positions.c.y)).toBeGreaterThanOrEqual(96)
  })
})

describe('client checks', () => {
  it('reports unconnected required outputs and empty configs', () => {
    const graph: FlowGraph = {
      nodes: [node('start', 'start'), node('msg', 'send_message', { text: '' }), node('opt', 'opt_in_request')],
      edges: [edge('e1', 'start', 'next', 'msg')],
    }
    const problems = clientChecks(graph)
    expect(problems.start).toBeUndefined()
    expect(problems.msg.map((problem) => problem.kind)).toEqual(['config', 'handle'])
    expect(problems.msg[1]).toMatchObject({ handle: 'next', message: 'Connect “Next” to a next step.' })
    expect(nodeProblems(graph.nodes[2], graph.edges)).toEqual([])
  })

  it('groups and sorts server issues', () => {
    const issues = [
      { severity: 'warning' as const, code: 'w', message: 'W', node_id: 'a', field: null },
      { severity: 'error' as const, code: 'e', message: 'E', node_id: null, field: null },
    ]
    expect(Object.keys(issuesByNode(issues)).sort()).toEqual(['', 'a'])
    expect(sortIssues(issues).map((issue) => issue.code)).toEqual(['e', 'w'])
  })
})

describe('variables', () => {
  const graph: FlowGraph = {
    nodes: [
      node('start', 'start'),
      node('q1', 'ask_question', { text: 'City?', save_to: { kind: 'variable', key: 'city' } }),
      node('q2', 'ask_question', { text: 'Name?', save_to: { kind: 'contact_name' } }),
      node('q3', 'ask_question', { text: 'Size?', save_to: { kind: 'variable', key: 'size' } }),
      node('msg', 'send_message', { text: 'Hi {{city}} {{ contact.name }}' }),
    ],
    edges: [edge('e1', 'start', 'next', 'q1'), edge('e2', 'q1', 'answered', 'q2'), edge('e3', 'q2', 'answered', 'msg'), edge('e4', 'msg', 'next', 'q1')],
  }

  it('lists variables saved before a step, following edges backwards', () => {
    expect(upstreamNodeIds(graph, 'msg')).toEqual(new Set(['q2', 'q1', 'start', 'msg']))
    expect(variablesBefore(graph, 'msg')).toEqual(['city'])
    expect(variablesBefore(graph, 'q1')).toEqual(['city'])
    expect(variablesBefore(graph, 'start')).toEqual([])
    expect(allVariables(graph)).toEqual(['city', 'size'])
  })

  it('finds and inserts placeholders', () => {
    expect(placeholders('Hi {{city}} {{ contact.name }}')).toEqual(['city', 'contact.name'])
    expect(insertPlaceholder('Hello !', 'city', 6)).toEqual({ text: 'Hello {{city}}!', caret: 14 })
    expect(insertPlaceholder('Hello there', 'last_reply', 6, 11)).toEqual({ text: 'Hello {{last_reply}}', caret: 20 })
    expect(insertPlaceholder('', 'attr.')).toEqual({ text: '{{attr.}}', caret: 7 })
  })
})

describe('summaries', () => {
  it('previews each step briefly', () => {
    expect(nodeSummary('start', { trigger: 'keyword', keywords: ['menu', 'hi'] })).toBe('Keyword: menu, hi')
    expect(nodeSummary('send_message', { text: '', media_id: 'f1', media_type: 'document', media_name: 'menu.pdf' })).toBe('menu.pdf')
    expect(nodeSummary('ask_question', { text: 'City?', save_to: { kind: 'variable', key: 'city' } })).toBe('City? · Saves to {{city}}')
    expect(nodeSummary('add_tags', { tag_ids: ['a', 'b'] })).toBe('2 tags')
    expect(nodeSummary('send_message', {})).toBe('')
    expect(waitLabel({ amount: 1, unit: 'hours' })).toMatch(/1 hour/)
  })
})
