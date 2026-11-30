/** Listens for the editor's keyboard shortcuts on the window. */
import { useEffect, useEffectEvent, type RefObject } from 'react'
import { arrowStep, isTypingTarget, matchShortcut, type ShortcutAction } from './shortcuts'

type Step = { dx: number; dy: number }

export type EditorShortcutHandlers = {
  /** The editor element; key presses from elsewhere on the page (the sidebar) are ignored. */
  regionRef: RefObject<HTMLElement | null>
  /** Off while a dialog is open. */
  enabled: boolean
  /** Runs an action; returns false when it didn't apply, so the browser's default runs. */
  onAction: (action: ShortcutAction) => boolean
  onArrow: (step: Step) => boolean
}

/** Widgets whose own arrow keys must keep working. */
const ARROW_WIDGETS = '[role="radiogroup"],[role="listbox"],[role="menu"],[role="menubar"],[role="tablist"],[role="slider"],[role="grid"],input[type="radio"],input[type="range"]'

const REPEATABLE: ReadonlySet<ShortcutAction> = new Set(['undo', 'redo', 'zoomIn', 'zoomOut'])

export function useEditorShortcuts({ regionRef, enabled, onAction, onArrow }: EditorShortcutHandlers) {
  const handle = useEffectEvent((event: KeyboardEvent) => {
    if (!enabled || event.defaultPrevented || event.isComposing) return
    const target = event.target instanceof HTMLElement ? event.target : null
    if (isTypingTarget(target)) return
    if (target?.closest('[role="dialog"],[aria-modal="true"]')) return
    const region = regionRef.current
    const onPage = !target || target === document.body || target === document.documentElement
    if (!onPage && !(region && target && region.contains(target))) return

    const action = matchShortcut(event)
    if (action) {
      // Copy keeps working for text the person selected (e.g. in a message preview).
      if ((action === 'copy' || action === 'cut') && window.getSelection()?.toString()) return
      // Holding a key repeats moves, zoom and undo, but not one-off actions like paste.
      if (event.repeat && !REPEATABLE.has(action)) {
        event.preventDefault()
        return
      }
      if (onAction(action)) event.preventDefault()
      return
    }
    const step = arrowStep(event)
    if (step && !target?.closest(ARROW_WIDGETS) && onArrow(step)) event.preventDefault()
  })

  useEffect(() => {
    const listener = (event: KeyboardEvent) => handle(event)
    window.addEventListener('keydown', listener)
    return () => window.removeEventListener('keydown', listener)
  }, [])
}
