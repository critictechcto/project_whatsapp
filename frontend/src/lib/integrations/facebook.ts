import { useEffect, useState } from 'react'
import type { EmbeddedSignupRequest, SignupConfig } from '../../api/types'
import { loadScript } from './loadScript'

/** What Embedded Signup returns; post it to `POST /api/v1/whatsapp/embedded-signup/`. */
export type EmbeddedSignupResult = Required<Pick<EmbeddedSignupRequest, 'code' | 'waba_id'>> & {
  phone_number_id: string
  business_id: string
}

export class EmbeddedSignupCancelled extends Error {
  readonly step: string | null
  constructor(step: string | null = null) {
    super('WhatsApp signup was closed before it finished.')
    this.name = 'EmbeddedSignupCancelled'
    this.step = step
  }
}

/** Meta's setup finished, but its window was closed without the last click, so there is no code to connect with. */
export class EmbeddedSignupUnfinished extends Error {
  constructor() {
    super("Meta's window was closed before the last step.")
    this.name = 'EmbeddedSignupUnfinished'
  }
}

/** An error Meta showed in its window. `metaMessage` is Meta's text: cleaned and shortened, but only ever plain text. */
export class EmbeddedSignupFailed extends Error {
  readonly metaMessage: string
  readonly code: string
  readonly sessionId: string
  constructor(data: SessionInfo['data']) {
    super('Meta reported an error during WhatsApp signup.')
    this.name = 'EmbeddedSignupFailed'
    this.metaMessage = plainText(data?.error_message, 300)
    this.code = reference(data?.error_code)
    this.sessionId = reference(data?.session_id)
  }
}

export interface EmbeddedSignupLauncher {
  /** Opens Meta's Embedded Signup popup. Must be called from a click handler (popup blockers). */
  launch(config: SignupConfig): Promise<EmbeddedSignupResult>
}

type FacebookSdk = {
  init(options: { appId: string; autoLogAppEvents: boolean; xfbml: boolean; version: string }): void
  login(
    callback: (response: { authResponse?: { code?: string } | null; status?: string }) => void,
    options: Record<string, unknown>,
  ): void
}

declare global {
  interface Window {
    FB?: FacebookSdk
    fbAsyncInit?: () => void
  }
}

type SessionInfo = {
  type?: string
  event?: string
  data?: {
    phone_number_id?: string
    waba_id?: string
    business_id?: string
    current_step?: string
    error_message?: unknown
    error_code?: unknown
    session_id?: unknown
  }
}

/** One line without control or text-direction characters, at most `max` characters. */
function plainText(value: unknown, max: number): string {
  if (typeof value !== 'string') return ''
  const text = value.replace(/[\p{Cc}\u2028\u2029\u202A-\u202E\u2066-\u2069]+/gu, ' ').replace(/\s+/g, ' ').trim()
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

/** An error code or session id for support, or '' when it doesn't look like one. */
function reference(value: unknown): string {
  const text = typeof value === 'number' || typeof value === 'string' ? String(value) : ''
  return /^[\w.:-]{1,100}$/.test(text) ? text : ''
}

/** How long to wait for Meta's last event when its window closes without a code. */
const CLOSED_GRACE_MS = 1000

let initialisedAppId: string | null = null

async function ensureSdk(config: SignupConfig): Promise<FacebookSdk> {
  await loadScript('https://connect.facebook.net/en_US/sdk.js', { crossorigin: 'anonymous' })
  const fb = window.FB
  if (!fb) throw new Error('Facebook SDK did not initialise')
  if (initialisedAppId !== config.app_id) {
    fb.init({ appId: config.app_id, autoLogAppEvents: true, xfbml: false, version: config.graph_api_version })
    initialisedAppId = config.app_id
  }
  return fb
}

const realLauncher: EmbeddedSignupLauncher = {
  async launch(config) {
    const fb = await ensureSdk(config)

    return new Promise<EmbeddedSignupResult>((resolve, reject) => {
      let session: SessionInfo['data'] | null = null
      let code: string | null = null
      let cancelled = false
      let cancelledStep: string | null = null
      let failure: EmbeddedSignupFailed | null = null
      let closed = false
      let settled = false

      const fail = (error: Error) => {
        if (settled) return
        settled = true
        window.removeEventListener('message', onMessage)
        reject(error)
      }

      /** The window closed without a code: the events Meta sent say why. */
      const failClosed = () => fail(failure ?? (session ? new EmbeddedSignupUnfinished() : new EmbeddedSignupCancelled(cancelledStep)))

      const finish = () => {
        if (settled || !code || !session?.waba_id) return
        settled = true
        window.removeEventListener('message', onMessage)
        resolve({
          code,
          waba_id: session.waba_id,
          phone_number_id: session.phone_number_id ?? '',
          business_id: session.business_id ?? '',
        })
      }

      const onMessage = (event: MessageEvent) => {
        if (!/(^|\.)facebook\.com$/.test(new URL(event.origin).hostname)) return
        let payload: SessionInfo
        try {
          payload = typeof event.data === 'string' ? (JSON.parse(event.data) as SessionInfo) : (event.data as SessionInfo)
        } catch {
          return
        }
        if (payload?.type !== 'WA_EMBEDDED_SIGNUP') return
        if (payload.event === 'ERROR' || (payload.event === 'CANCEL' && (payload.data?.error_code || payload.data?.error_message))) {
          failure = new EmbeddedSignupFailed(payload.data)
        } else if (payload.event === 'CANCEL') {
          cancelled = true
          cancelledStep = payload.data?.current_step ?? null
        } else if (payload.event === 'FINISH' || payload.event === 'FINISH_ONLY_WABA') {
          session = payload.data ?? null
          failure = null // The person got past it.
          finish()
        } else return
        if (closed) failClosed()
      }
      window.addEventListener('message', onMessage)

      fb.login(
        (response) => {
          code = response.authResponse?.code ?? null
          if (!code) {
            closed = true
            if (session || failure || cancelled) failClosed()
            else setTimeout(failClosed, CLOSED_GRACE_MS)
            return
          }
          // The session-info message can arrive after the login callback.
          finish()
          setTimeout(
            () => fail(failure ?? new Error('Meta did not return the WhatsApp Business Account. Please try again.')),
            10_000,
          )
        },
        {
          config_id: config.config_id,
          response_type: 'code',
          override_default_response_type: true,
          // v5 returns no `waba_id`, so stay on v4. Meta ignores `sessionInfoVersion` in v4.
          extras: { version: 'v4', setup: {} },
        },
      )
    })
  },
}

/** Mock launcher: resolves with fake ids after a short delay, no popup. */
export const mockEmbeddedSignupLauncher: EmbeddedSignupLauncher = {
  launch: () =>
    new Promise((resolve) =>
      setTimeout(
        () =>
          resolve({
            code: `mock-code-${Date.now()}`,
            waba_id: '109283746501928',
            phone_number_id: '110293847561029',
            business_id: '564738291056473',
          }),
        900,
      ),
    ),
}

/**
 * Embedded Signup behind an interface. In mock mode no Meta script is loaded.
 * `ready` turns true once the SDK has loaded (immediately in mock mode).
 */
export function useFacebookSdk(config: SignupConfig | undefined): { ready: boolean; error: Error | null; launcher: EmbeddedSignupLauncher } {
  const isMock = import.meta.env.VITE_API_MODE === 'mock'
  const [state, setState] = useState<{ ready: boolean; error: Error | null }>({ ready: isMock, error: null })

  useEffect(() => {
    if (isMock || !config) return
    let active = true
    ensureSdk(config).then(
      () => active && setState({ ready: true, error: null }),
      (error: unknown) => active && setState({ ready: false, error: error instanceof Error ? error : new Error(String(error)) }),
    )
    return () => {
      active = false
    }
  }, [isMock, config])

  return { ...state, launcher: isMock ? mockEmbeddedSignupLauncher : realLauncher }
}
