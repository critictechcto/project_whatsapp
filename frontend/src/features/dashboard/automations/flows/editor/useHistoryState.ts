/** State with undo and redo, for the editor's graph. */
import { useCallback, useMemo, useRef, useState } from 'react'

const LIMIT = 100
/** Changes with the same key closer together than this are one undo step (a drag, typing in a field). */
export const COALESCE_MS = 800

export type HistoryState<T> = {
  state: T
  /** Updates without an undo step (selection, measured sizes). */
  set: (update: (current: T) => T) => void
  /** Updates and records the previous state for undo; `key` merges quick repeats into one step. */
  commit: (update: (current: T) => T, key?: string) => void
  undo: () => boolean
  redo: () => boolean
  /** Replaces the state and forgets the history (e.g. after restoring a version). */
  reset: (next: T) => void
}

export function useHistoryState<T>(initial: () => T): HistoryState<T> {
  const [state, setState] = useState(initial)
  // The latest state, updated synchronously so several updates in one event chain correctly.
  const latest = useRef(state)
  const past = useRef<T[]>([])
  const future = useRef<T[]>([])
  const last = useRef<{ key: string | null; at: number }>({ key: null, at: 0 })

  const apply = useCallback((next: T) => {
    latest.current = next
    setState(next)
  }, [])

  const set = useCallback(
    (update: (current: T) => T) => {
      const next = update(latest.current)
      if (next !== latest.current) apply(next)
    },
    [apply],
  )

  const commit = useCallback(
    (update: (current: T) => T, key?: string) => {
      const current = latest.current
      const next = update(current)
      if (next === current) return
      const at = Date.now()
      const merge = key !== undefined && last.current.key === key && at - last.current.at < COALESCE_MS
      if (!merge) {
        past.current.push(current)
        if (past.current.length > LIMIT) past.current.shift()
        future.current = []
      }
      last.current = { key: key ?? null, at }
      apply(next)
    },
    [apply],
  )

  const undo = useCallback(() => {
    const previous = past.current.pop()
    if (previous === undefined) return false
    future.current.push(latest.current)
    last.current = { key: null, at: 0 }
    apply(previous)
    return true
  }, [apply])

  const redo = useCallback(() => {
    const next = future.current.pop()
    if (next === undefined) return false
    past.current.push(latest.current)
    last.current = { key: null, at: 0 }
    apply(next)
    return true
  }, [apply])

  const reset = useCallback(
    (next: T) => {
      past.current = []
      future.current = []
      last.current = { key: null, at: 0 }
      apply(next)
    },
    [apply],
  )

  return useMemo(() => ({ state, set, commit, undo, redo, reset }), [state, set, commit, undo, redo, reset])
}
