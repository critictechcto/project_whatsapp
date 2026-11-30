/** Keyboard shortcuts of the flow editor: matching key presses, and the list shown in the help dialog. */

export type ShortcutAction =
  | 'undo'
  | 'redo'
  | 'copy'
  | 'cut'
  | 'paste'
  | 'duplicate'
  | 'selectAll'
  | 'deselect'
  | 'save'
  | 'validate'
  | 'tidy'
  | 'zoomIn'
  | 'zoomOut'
  | 'zoomReset'
  | 'fitView'
  | 'zoomSelection'
  | 'help'

type KeyInput = Pick<KeyboardEvent, 'key' | 'code' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>

/** Ctrl on Windows and Linux, ⌘ on a Mac (either is accepted everywhere). */
function hasMod(event: KeyInput): boolean {
  return event.ctrlKey || event.metaKey
}

/** The editor action for a key press, or null. Arrow keys are handled by `arrowStep`. */
export function matchShortcut(event: KeyInput): ShortcutAction | null {
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key
  if (hasMod(event)) {
    if (event.altKey) return null
    if (key === 'z') return event.shiftKey ? 'redo' : 'undo'
    if (key === 'y' && !event.shiftKey) return 'redo'
    if (event.shiftKey) return null
    switch (key) {
      case 'c':
        return 'copy'
      case 'x':
        return 'cut'
      case 'v':
        return 'paste'
      case 'd':
        return 'duplicate'
      case 'a':
        return 'selectAll'
      case 's':
        return 'save'
      case 'Enter':
        return 'validate'
      case '=':
      case '+':
        return 'zoomIn'
      case '-':
        return 'zoomOut'
      case '0':
        return 'zoomReset'
      default:
        return null
    }
  }
  if (event.altKey) return event.shiftKey && event.code === 'KeyT' ? 'tidy' : null
  if (key === 'Escape') return 'deselect'
  if (key === '?') return 'help'
  if (key === '+' || key === '=') return 'zoomIn'
  if (key === '-' || key === '_') return 'zoomOut'
  if (event.shiftKey) return null
  if (key === '0') return 'zoomReset'
  if (key === '1') return 'fitView'
  if (key === '2') return 'zoomSelection'
  return null
}

/** Grid steps an arrow key moves by (Shift moves 4×); null for other keys or with Ctrl/⌘/Alt. */
export function arrowStep(event: KeyInput): { dx: number; dy: number } | null {
  if (hasMod(event) || event.altKey) return null
  const step = event.shiftKey ? 4 : 1
  switch (event.key) {
    case 'ArrowLeft':
      return { dx: -step, dy: 0 }
    case 'ArrowRight':
      return { dx: step, dy: 0 }
    case 'ArrowUp':
      return { dx: 0, dy: -step }
    case 'ArrowDown':
      return { dx: 0, dy: step }
    default:
      return null
  }
}

/** Whether the key press happened in a text field, where it must type rather than act. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (tag !== 'INPUT') return false
  const type = (target as HTMLInputElement).type
  return !['button', 'checkbox', 'radio', 'submit', 'reset', 'range', 'color', 'file'].includes(type)
}

export function isMacPlatform(): boolean {
  return typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.userAgent)
}

/** Key labels for the help dialog; `Mod` becomes Ctrl or ⌘. */
export type ShortcutRow = { keys: string[][]; label: string; editOnly?: boolean }
export type ShortcutGroup = { title: string; rows: ShortcutRow[] }

export const shortcutGroups: ShortcutGroup[] = [
  {
    title: 'Move around',
    rows: [
      { keys: [['Drag empty space'], ['Space', 'Drag']], label: 'Move the canvas' },
      { keys: [['Scroll']], label: 'Move the canvas (Shift + scroll moves sideways)' },
      { keys: [['←', '↑', '→', '↓']], label: 'Move the canvas when no step is selected (Shift moves further)' },
      { keys: [['Tab']], label: 'Go to the next step (Enter selects it)' },
    ],
  },
  {
    title: 'Zoom',
    rows: [
      { keys: [['+'], ['Mod', '+']], label: 'Zoom in' },
      { keys: [['−'], ['Mod', '−']], label: 'Zoom out' },
      { keys: [['Mod', 'Scroll'], ['Pinch']], label: 'Zoom at the pointer' },
      { keys: [['0'], ['Mod', '0']], label: 'Zoom to 100%' },
      { keys: [['1']], label: 'Fit the whole flow' },
      { keys: [['2']], label: 'Zoom to the selected steps' },
    ],
  },
  {
    title: 'Select',
    rows: [
      { keys: [['Click']], label: 'Select a step' },
      { keys: [['Mod', 'Click']], label: 'Add a step to the selection' },
      { keys: [['Shift', 'Drag']], label: 'Select steps in a box' },
      { keys: [['Mod', 'A']], label: 'Select every step' },
      { keys: [['Esc']], label: 'Clear the selection' },
    ],
  },
  {
    title: 'Edit',
    rows: [
      { keys: [['←', '↑', '→', '↓']], label: 'Move the selected steps (Shift moves further)', editOnly: true },
      { keys: [['Mod', 'Z']], label: 'Undo', editOnly: true },
      { keys: [['Mod', 'Shift', 'Z'], ['Mod', 'Y']], label: 'Redo', editOnly: true },
      { keys: [['Mod', 'C']], label: 'Copy the selected steps', editOnly: true },
      { keys: [['Mod', 'X']], label: 'Cut the selected steps', editOnly: true },
      { keys: [['Mod', 'V']], label: 'Paste (at the pointer when it’s on the canvas)', editOnly: true },
      { keys: [['Mod', 'D']], label: 'Duplicate the selected steps', editOnly: true },
      { keys: [['Delete'], ['Backspace']], label: 'Delete the selected steps or connection', editOnly: true },
      { keys: [['Shift', 'Alt', 'T']], label: 'Tidy up the layout', editOnly: true },
    ],
  },
  {
    title: 'Flow',
    rows: [
      { keys: [['Mod', 'S']], label: 'Save now', editOnly: true },
      { keys: [['Mod', 'Enter']], label: 'Check the flow for problems', editOnly: true },
      { keys: [['?']], label: 'Show these shortcuts' },
    ],
  },
]
