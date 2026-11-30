import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { arrowStep, isTypingTarget, matchShortcut } from './shortcuts'
import { COALESCE_MS, useHistoryState } from './useHistoryState'

function key(keyName: string, options: Partial<{ code: string; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; altKey: boolean }> = {}) {
  return { key: keyName, code: options.code ?? '', ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, ...options }
}

describe('matchShortcut', () => {
  it('maps Ctrl and ⌘ combinations', () => {
    expect(matchShortcut(key('z', { ctrlKey: true }))).toBe('undo')
    expect(matchShortcut(key('z', { metaKey: true }))).toBe('undo')
    expect(matchShortcut(key('Z', { ctrlKey: true, shiftKey: true }))).toBe('redo')
    expect(matchShortcut(key('y', { ctrlKey: true }))).toBe('redo')
    expect(matchShortcut(key('c', { ctrlKey: true }))).toBe('copy')
    expect(matchShortcut(key('x', { ctrlKey: true }))).toBe('cut')
    expect(matchShortcut(key('v', { metaKey: true }))).toBe('paste')
    expect(matchShortcut(key('d', { ctrlKey: true }))).toBe('duplicate')
    expect(matchShortcut(key('a', { ctrlKey: true }))).toBe('selectAll')
    expect(matchShortcut(key('s', { ctrlKey: true }))).toBe('save')
    expect(matchShortcut(key('Enter', { ctrlKey: true }))).toBe('validate')
    expect(matchShortcut(key('=', { ctrlKey: true }))).toBe('zoomIn')
    expect(matchShortcut(key('-', { ctrlKey: true }))).toBe('zoomOut')
    expect(matchShortcut(key('0', { ctrlKey: true }))).toBe('zoomReset')
    expect(matchShortcut(key('c', { ctrlKey: true, shiftKey: true }))).toBeNull()
    expect(matchShortcut(key('z', { ctrlKey: true, altKey: true }))).toBeNull()
  })

  it('maps single keys for zoom, help and selection', () => {
    expect(matchShortcut(key('+', { shiftKey: true }))).toBe('zoomIn')
    expect(matchShortcut(key('='))).toBe('zoomIn')
    expect(matchShortcut(key('-'))).toBe('zoomOut')
    expect(matchShortcut(key('0'))).toBe('zoomReset')
    expect(matchShortcut(key('1'))).toBe('fitView')
    expect(matchShortcut(key('2'))).toBe('zoomSelection')
    expect(matchShortcut(key('?', { shiftKey: true }))).toBe('help')
    expect(matchShortcut(key('Escape'))).toBe('deselect')
    expect(matchShortcut(key('t'))).toBeNull()
    expect(matchShortcut(key('!', { shiftKey: true, code: 'Digit1' }))).toBeNull()
  })

  it('tidies with Shift+Alt+T whatever character the layout types', () => {
    expect(matchShortcut(key('ˇ', { shiftKey: true, altKey: true, code: 'KeyT' }))).toBe('tidy')
    expect(matchShortcut(key('t', { altKey: true, code: 'KeyT' }))).toBeNull()
  })
})

describe('arrowStep', () => {
  it('moves one grid step, or four with Shift', () => {
    expect(arrowStep(key('ArrowRight'))).toEqual({ dx: 1, dy: 0 })
    expect(arrowStep(key('ArrowUp', { shiftKey: true }))).toEqual({ dx: 0, dy: -4 })
    expect(arrowStep(key('ArrowLeft', { ctrlKey: true }))).toBeNull()
    expect(arrowStep(key('a'))).toBeNull()
  })
})

describe('isTypingTarget', () => {
  it('is true for text fields only', () => {
    const text = document.createElement('input')
    const checkbox = Object.assign(document.createElement('input'), { type: 'checkbox' })
    const editable = document.createElement('div')
    editable.contentEditable = 'true'
    Object.defineProperty(editable, 'isContentEditable', { value: true })
    expect(isTypingTarget(text)).toBe(true)
    expect(isTypingTarget(document.createElement('textarea'))).toBe(true)
    expect(isTypingTarget(document.createElement('select'))).toBe(true)
    expect(isTypingTarget(editable)).toBe(true)
    expect(isTypingTarget(checkbox)).toBe(false)
    expect(isTypingTarget(document.createElement('button'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})

describe('useHistoryState', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('undoes and redoes committed changes, but not plain sets', () => {
    const { result } = renderHook(() => useHistoryState(() => 0))
    act(() => result.current.commit((value) => value + 1))
    act(() => result.current.commit((value) => value + 1))
    act(() => result.current.set((value) => value + 10))
    expect(result.current.state).toBe(12)

    act(() => void result.current.undo())
    expect(result.current.state).toBe(1)
    act(() => void result.current.redo())
    expect(result.current.state).toBe(12)
    act(() => void result.current.undo())
    act(() => void result.current.undo())
    expect(result.current.state).toBe(0)
    let undone = true
    act(() => {
      undone = result.current.undo()
    })
    expect(undone).toBe(false)

    // A new change drops the redo history.
    act(() => result.current.commit(() => 5))
    let redone = true
    act(() => {
      redone = result.current.redo()
    })
    expect(redone).toBe(false)
  })

  it('merges quick changes with the same key into one step', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useHistoryState(() => ''))
    for (const letter of 'Hi') act(() => result.current.commit((value) => value + letter, 'text'))
    vi.advanceTimersByTime(COALESCE_MS + 1)
    act(() => result.current.commit((value) => value + '!', 'text'))
    expect(result.current.state).toBe('Hi!')
    act(() => void result.current.undo())
    expect(result.current.state).toBe('Hi')
    act(() => void result.current.undo())
    expect(result.current.state).toBe('')
  })

  it('ignores updates that change nothing, and reset forgets the history', () => {
    const { result } = renderHook(() => useHistoryState(() => ({ n: 1 })))
    act(() => result.current.commit((value) => value))
    let undone = true
    act(() => {
      undone = result.current.undo()
    })
    expect(undone).toBe(false)
    act(() => result.current.commit(() => ({ n: 2 })))
    act(() => result.current.reset({ n: 9 }))
    act(() => {
      undone = result.current.undo()
    })
    expect(undone).toBe(false)
    expect(result.current.state).toEqual({ n: 9 })
  })
})
