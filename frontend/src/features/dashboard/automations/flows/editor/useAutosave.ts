import { useCallback, useEffect, useRef, useState } from 'react'

export type SaveStatus = 'saved' | 'pending' | 'saving' | 'error'

export const AUTOSAVE_DELAY_MS = 800

/**
 * Saves `json` with `request` about `delay` ms after it stops changing. Saves run one at a time;
 * `flush()` saves now (and waits for a save under way). Unsaved changes are sent on unmount and
 * the browser warns before the tab closes while a change isn't saved.
 */
export function useAutosave(json: string, request: (json: string) => Promise<unknown>, { delay = AUTOSAVE_DELAY_MS }: { delay?: number } = {}) {
  const [savedJson, setSavedJson] = useState(json)
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)
  const saved = useRef(json)
  const latest = useRef(json)
  const requestRef = useRef(request)
  const inFlight = useRef<Promise<unknown> | null>(null)

  useEffect(() => {
    requestRef.current = request
    latest.current = json
  })

  const flush = useCallback(async (): Promise<boolean> => {
    while (inFlight.current) await inFlight.current.catch(() => undefined)
    const body = latest.current
    if (body === saved.current) return true
    setSaving(true)
    setFailed(false)
    const promise = requestRef.current(body)
    inFlight.current = promise
    try {
      await promise
      saved.current = body
      setSavedJson(body)
      return true
    } catch {
      setFailed(true)
      return false
    } finally {
      if (inFlight.current === promise) inFlight.current = null
      setSaving(false)
    }
  }, [])

  /** Marks `next` as saved without sending it (after a restore replaces the draft). */
  const reset = useCallback((next: string) => {
    saved.current = next
    latest.current = next
    setSavedJson(next)
    setFailed(false)
  }, [])

  useEffect(() => {
    latest.current = json
    if (json === saved.current) return
    const timer = window.setTimeout(() => void flush(), delay)
    return () => window.clearTimeout(timer)
  }, [json, delay, flush])

  const dirty = json !== savedJson
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  useEffect(() => {
    const latestBox = latest
    const savedBox = saved
    const requestBox = requestRef
    return () => {
      if (latestBox.current !== savedBox.current) void requestBox.current(latestBox.current).catch(() => undefined)
    }
  }, [])

  const status: SaveStatus = saving ? 'saving' : failed ? 'error' : dirty ? 'pending' : 'saved'
  return { status, dirty, flush, reset }
}
