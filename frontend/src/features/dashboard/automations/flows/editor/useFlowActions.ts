import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { errorMessage } from '../../../../../api/errors'
import { useToast } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { isFeatureGateError } from '../../api'
import { flowIssuesFromError, flowKeys, flowRequests, type Flow, type FlowIssue, type FlowVersion } from '../api'

type Options = {
  flow: Flow
  /** Saves the draft now; false when it couldn't be saved. */
  flush: () => Promise<boolean>
  /** A restored version replaced the draft. */
  onRestored: (flow: Flow) => void
}

/** Stores a flow returned by a write in the detail cache and refreshes the flow list. */
export function useSetFlow() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  return (next: Flow) => {
    queryClient.setQueryData(flowKeys.detail(workspaceId, next.id), next)
    void queryClient.invalidateQueries({ queryKey: flowKeys.lists(workspaceId) })
  }
}

/** Validate, publish, pause/activate, rename and restore, with the issues and plan gate they report. */
export function useFlowActions({ flow, flush, onRestored }: Options) {
  const setFlow = useSetFlow()
  const { toast } = useToast()
  const [issues, setIssues] = useState<FlowIssue[] | null>(null)
  const [issuesOpen, setIssuesOpen] = useState(false)
  const [gated, setGated] = useState(false)
  const [busy, setBusy] = useState({ validating: false, publishing: false, toggling: false })

  const withBusy = async (key: keyof typeof busy, run: () => Promise<void>) => {
    setBusy((current) => ({ ...current, [key]: true }))
    try {
      await run()
    } finally {
      setBusy((current) => ({ ...current, [key]: false }))
    }
  }

  const saveFirst = async () => {
    if (await flush()) return true
    toast({ title: 'Couldn’t save your changes', description: 'Check your connection and try again.', tone: 'error' })
    return false
  }

  const showError = (error: unknown) => {
    const found = flowIssuesFromError(error)
    if (found) {
      setIssues(found)
      setIssuesOpen(true)
      toast({ title: 'Fix the problems first', description: 'The list below the canvas shows what to change.', tone: 'error' })
      return
    }
    if (isFeatureGateError(error)) {
      setGated(true)
      return
    }
    toast({ title: errorMessage(error), tone: 'error' })
  }

  const validate = () =>
    withBusy('validating', async () => {
      if (!(await saveFirst())) return
      try {
        const result = await flowRequests.validate(flow.id)
        setIssues(result.issues)
        setIssuesOpen(true)
      } catch (error) {
        showError(error)
      }
    })

  const publish = () =>
    withBusy('publishing', async () => {
      if (!(await saveFirst())) return
      try {
        const next = await flowRequests.publish(flow.id)
        setFlow(next)
        setIssues(null)
        setIssuesOpen(false)
        setGated(false)
        toast({ title: next.published_version ? `Published version ${next.published_version.number}` : 'Published', tone: 'success' })
      } catch (error) {
        showError(error)
      }
    })

  const toggleActive = () =>
    withBusy('toggling', async () => {
      const pausing = flow.status === 'active'
      try {
        const next = pausing ? await flowRequests.pause(flow.id) : await flowRequests.activate(flow.id)
        setFlow(next)
        toast({ title: pausing ? 'Flow paused' : 'Flow active', tone: 'success' })
      } catch (error) {
        showError(error)
      }
    })

  const rename = async (name: string) => {
    try {
      setFlow(await flowRequests.update(flow.id, { name, priority: flow.priority, session_timeout_minutes: flow.session_timeout_minutes }))
    } catch (error) {
      toast({ title: errorMessage(error, 'Couldn’t rename the flow.'), tone: 'error' })
      throw error
    }
  }

  const restore = async (version: FlowVersion) => {
    if (!(await saveFirst())) throw new Error('unsaved')
    const next = await flowRequests.restore(flow.id, version.id)
    setFlow(next)
    setIssues(null)
    setIssuesOpen(false)
    onRestored(next)
    toast({ title: `Version ${version.number} restored to the draft`, tone: 'success' })
  }

  return { issues, issuesOpen, setIssuesOpen, gated, busy, validate, publish, toggleActive, rename, restore }
}
