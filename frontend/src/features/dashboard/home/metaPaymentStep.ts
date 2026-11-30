import { useState } from 'react'

/**
 * "Add a payment method in WhatsApp Manager" is a manual checklist step: UpChatz can't see the
 * payment method on the business's WhatsApp Business Account, and no failed messages is no proof of
 * one, so the person marks it done. The onboarding API has no generic per-step flag, so "done" is
 * kept in this browser's localStorage per workspace. Storage may be unavailable (private window,
 * blocked site data): every access is guarded and the step then simply starts as not done.
 */
export const metaPaymentStepKey = (workspaceId: string) => `upchatz.metaPaymentStep.${workspaceId}`

function readDone(workspaceId: string): boolean {
  try {
    return window.localStorage.getItem(metaPaymentStepKey(workspaceId)) === 'done'
  } catch {
    return false
  }
}

function writeDone(workspaceId: string, done: boolean) {
  try {
    if (done) window.localStorage.setItem(metaPaymentStepKey(workspaceId), 'done')
    else window.localStorage.removeItem(metaPaymentStepKey(workspaceId))
  } catch {
    // Not saved; the step still shows as done until the page is reloaded.
  }
}

/** Whether this person marked the step done for the workspace, and a setter. */
export function useMetaPaymentStep(workspaceId: string): [boolean, (done: boolean) => void] {
  const [state, setState] = useState(() => ({ workspaceId, done: readDone(workspaceId) }))
  // Re-read when switching workspaces without a remount.
  const current = state.workspaceId === workspaceId ? state : { workspaceId, done: readDone(workspaceId) }
  if (current !== state) setState(current)
  const setDone = (done: boolean) => {
    writeDone(workspaceId, done)
    setState({ workspaceId, done })
  }
  return [current.done, setDone]
}
