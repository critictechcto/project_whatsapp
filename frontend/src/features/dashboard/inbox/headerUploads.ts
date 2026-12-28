import { useSyncExternalStore } from 'react'

/**
 * Header file uploads running anywhere in the dashboard, so a form can disable its Next, Save or
 * Publish button until the file id it will save exists.
 */
let running = 0
const listeners = new Set<() => void>()

export function trackHeaderUpload(busy: boolean) {
  running = Math.max(0, running + (busy ? 1 : -1))
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useHeaderUploadsBusy(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => running > 0,
    () => false,
  )
}
