import { createContext, useContext } from 'react'
import type { FlowIssue } from '../api'
import type { NodeProblem } from './checks'

/** What node cards need besides their own data: checks, server issues and the edit mode. */
export type EditorContextValue = {
  readOnly: boolean
  problems: Record<string, NodeProblem[]>
  /** Server issues from the last validate or publish, by node id. */
  issues: Record<string, FlowIssue[]>
  /** Output handles with an edge, by node id. */
  connected: Record<string, ReadonlySet<string>>
}

export const EditorContext = createContext<EditorContextValue>({ readOnly: true, problems: {}, issues: {}, connected: {} })

export function useEditorContext(): EditorContextValue {
  return useContext(EditorContext)
}
