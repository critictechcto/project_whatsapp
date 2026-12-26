import { renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SignupConfig } from '../../api/types'
import { EmbeddedSignupCancelled, EmbeddedSignupFailed, EmbeddedSignupUnfinished, useFacebookSdk } from './facebook'

vi.mock('./loadScript', () => ({ loadScript: async () => undefined }))

const config: SignupConfig = { app_id: '1', config_id: '2', graph_api_version: 'v24.0' }
const session = { phone_number_id: '110', waba_id: '109', business_id: '564' }

type LoginCallback = (response: { authResponse?: { code?: string } | null }) => void
const login = vi.fn<(callback: LoginCallback, options: Record<string, unknown>) => void>()

/** What Meta's window posts to the page. */
function post(event: string, data: Record<string, unknown>, origin = 'https://www.facebook.com') {
  window.dispatchEvent(new MessageEvent('message', { origin, data: JSON.stringify({ type: 'WA_EMBEDDED_SIGNUP', event, data }) }))
}

async function launch() {
  const { result } = renderHook(() => useFacebookSdk(config))
  await waitFor(() => expect(result.current.ready).toBe(true))
  const outcome = result.current.launcher.launch(config).then(
    (value) => ({ value, error: null }),
    (error: unknown) => ({ value: null, error }),
  )
  await waitFor(() => expect(login).toHaveBeenCalled())
  const [callback, options] = login.mock.lastCall!
  return { outcome, options, close: () => callback({ authResponse: null }), finish: () => callback({ authResponse: { code: 'the-code' } }) }
}

describe('Embedded Signup launcher', () => {
  beforeEach(() => {
    window.FB = { init: vi.fn(), login }
  })
  afterEach(() => {
    login.mockReset()
    delete window.FB
  })

  it('asks Meta for version 4', async () => {
    const { options, close } = await launch()
    expect(options).toEqual({
      config_id: '2',
      response_type: 'code',
      override_default_response_type: true,
      extras: { version: 'v4', setup: {} },
    })
    post('CANCEL', {})
    close()
  })

  it('returns the code and ids, whichever arrives first', async () => {
    const first = await launch()
    post('FINISH', session)
    first.finish()
    expect((await first.outcome).value).toEqual({ code: 'the-code', ...session })

    const second = await launch()
    second.finish()
    post('FINISH', session)
    expect((await second.outcome).value).toEqual({ code: 'the-code', ...session })
  })

  it('tells a window closed on the final screen from a cancel', async () => {
    const { outcome, close } = await launch()
    post('FINISH', session)
    close()
    expect((await outcome).error).toBeInstanceOf(EmbeddedSignupUnfinished)
  })

  it('waits a moment for the final event when the window closes first', async () => {
    const { outcome, close } = await launch()
    close()
    post('FINISH', session)
    expect((await outcome).error).toBeInstanceOf(EmbeddedSignupUnfinished)
  })

  it('reports a real cancel with its step, and a silent close too', async () => {
    const cancelled = await launch()
    post('CANCEL', { current_step: 'ASSET_SELECTION' })
    cancelled.close()
    expect((await cancelled.outcome).error).toMatchObject({ name: 'EmbeddedSignupCancelled', step: 'ASSET_SELECTION' })

    const silent = await launch()
    silent.close()
    expect((await silent.outcome).error).toBeInstanceOf(EmbeddedSignupCancelled)
  })

  it('keeps the error Meta reported, even when a cancel follows', async () => {
    const { outcome, close } = await launch()
    post('ERROR', { error_message: 'This number is in use.', error_code: 3441070, session_id: 'abc-123', timestamp: '1' })
    post('CANCEL', { current_step: 'PHONE_NUMBER_SETUP' })
    close()
    const { error } = await outcome
    expect(error).toBeInstanceOf(EmbeddedSignupFailed)
    expect(error).toMatchObject({ metaMessage: 'This number is in use.', code: '3441070', sessionId: 'abc-123' })
  })

  it('reads error details sent with a cancel event too', async () => {
    const { outcome, close } = await launch()
    post('CANCEL', { error_message: 'This number is in use.', error_code: 3441070, session_id: 'abc-123' })
    close()
    expect((await outcome).error).toMatchObject({ name: 'EmbeddedSignupFailed', code: '3441070' })
  })

  it('still connects when the person gets past an error', async () => {
    const { outcome, finish } = await launch()
    post('ERROR', { error_message: 'Wrong code', error_code: 1 })
    post('FINISH', session)
    finish()
    expect((await outcome).value).toMatchObject({ waba_id: '109' })
  })

  it("limits and cleans Meta's text, and drops malformed codes", async () => {
    const { outcome, close } = await launch()
    post('ERROR', { error_message: `a\n\u202e${'x'.repeat(1000)}`, error_code: { nested: true }, session_id: '<b>no</b>' })
    close()
    const error = (await outcome).error as EmbeddedSignupFailed
    expect(error.metaMessage).toHaveLength(300)
    expect(error.metaMessage.startsWith('a xxx')).toBe(true)
    expect(error).toMatchObject({ code: '', sessionId: '' })
  })

  it('ignores messages from other sites and odd data', async () => {
    const { outcome, close } = await launch()
    post('ERROR', { error_message: 'fake', error_code: 1 }, 'https://notfacebook.com')
    window.dispatchEvent(new MessageEvent('message', { origin: 'https://www.facebook.com', data: 'null' }))
    close()
    expect((await outcome).error).toBeInstanceOf(EmbeddedSignupCancelled)
  })
})
