import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Circle, ExternalLink } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, unwrap } from '../../../api/client'
import { errorMessage, isApiError } from '../../../api/errors'
import { queryKeys } from '../../../api/queryKeys'
import { Button, buttonClasses, Dialog, Spinner } from '../../../components/app'
import { metaFees, site } from '../../../config/site'
import { EmbeddedSignupCancelled, EmbeddedSignupFailed, EmbeddedSignupUnfinished, useFacebookSdk } from '../../../lib/integrations/facebook'
import { cn } from '../../../lib/cn'
import { useWorkspace } from '../../../lib/workspace'
import { WHATSAPP_MANAGER_URL } from '../analytics/metaSpend'
import { useEmailVerification } from '../auth/emailVerification'
import { EmailVerificationNotice } from '../auth/EmailVerificationNotice'
import { HelpLink } from '../help/HelpLink'
import { actionErrorMessage } from '../settings/ui/hooks'
import { Notice } from '../settings/ui/Notice'
import { needsTwoStepPin, setupSteps, signupErrorAdvice, type SetupStepState } from './meta'
import { isOnboardingInProgress, useSignupConfig, whatsappKeys } from './queries'
import { TwoStepPinForm } from './TwoStepPinForm'

type Phase =
  | { kind: 'intro'; message?: string }
  | { kind: 'meta' }
  | { kind: 'saving' }
  | { kind: 'meta-error'; error: EmbeddedSignupFailed }
  | { kind: 'progress'; accountId: string; phoneNumberId: string }
  | { kind: 'error'; message: string; quota: boolean }

export function ConnectWhatsAppDialog({ onClose }: { onClose: () => void }) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const [phase, setPhase] = useState<Phase>({ kind: 'intro' })
  const config = useSignupConfig(true)
  const { blocked, handleRejection } = useEmailVerification()
  // Meta's script isn't loaded, and its window never opens, while the email must be confirmed first.
  const sdk = useFacebookSdk(blocked ? undefined : config.data)
  const noticeRef = useRef<HTMLDivElement>(null)
  const busy = phase.kind === 'meta' || phase.kind === 'saving'
  const canStart = phase.kind === 'intro' || phase.kind === 'error' || phase.kind === 'meta-error'

  async function start() {
    if (!config.data || blocked) return
    setPhase({ kind: 'meta' })
    let result
    try {
      result = await sdk.launcher.launch(config.data)
    } catch (error) {
      if (error instanceof EmbeddedSignupCancelled) {
        setPhase({ kind: 'intro', message: 'The Facebook window was closed before signup finished, so nothing was connected.' })
      } else if (error instanceof EmbeddedSignupUnfinished) {
        setPhase({
          kind: 'intro',
          message: `Meta finished its part, but the window was closed too early, so your number isn't connected to ${site.name} yet. Open it again, choose the same business and number, and click the last button.`,
        })
      } else if (error instanceof EmbeddedSignupFailed) {
        setPhase({ kind: 'meta-error', error })
      } else {
        setPhase({ kind: 'error', message: errorMessage(error, "Meta's signup didn't finish. Please try again."), quota: false })
      }
      return
    }

    setPhase({ kind: 'saving' })
    try {
      const account = await unwrap(
        api.POST('/api/v1/whatsapp/embedded-signup/', {
          body: {
            code: result.code,
            waba_id: result.waba_id,
            phone_number_id: result.phone_number_id || undefined,
            business_id: result.business_id || undefined,
            coexistence: false,
          },
        }),
      )
      queryClient.setQueryData(whatsappKeys.detail(workspaceId, account.id), account)
      void queryClient.invalidateQueries({ queryKey: whatsappKeys.custom(workspaceId, 'accounts') })
      setPhase({ kind: 'progress', accountId: account.id, phoneNumberId: result.phone_number_id })
    } catch (error) {
      if (handleRejection(error)) {
        setPhase({ kind: 'intro' })
        return
      }
      setPhase({ kind: 'error', message: actionErrorMessage(error), quota: isApiError(error, 'quota_exceeded') })
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !busy && onClose()}
      dismissible={!busy}
      title="Connect WhatsApp"
      description="Connect a number through Meta's Embedded Signup."
      initialFocus={blocked ? noticeRef : undefined}
      footer={
        canStart ? (
          <>
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button
              onClick={() => void start()}
              disabled={blocked || !config.data || !sdk.ready}
              loading={!blocked && (config.isPending || (!sdk.ready && !sdk.error))}
            >
              {phase.kind === 'intro' ? 'Continue with Facebook' : 'Try again'}
            </Button>
          </>
        ) : phase.kind === 'progress' ? null : undefined
      }
    >
      {/* Stays mounted through Meta's window and saving, so a refusal by the API is announced when it appears. */}
      {phase.kind !== 'progress' && (
        <EmailVerificationNotice ref={noticeRef} action="connect a WhatsApp number" className={busy ? 'hidden' : 'mb-4'} />
      )}
      {canStart ? (
        <div className="flex flex-col gap-4 text-sm">
          {phase.kind === 'intro' && phase.message && (
            <Notice tone="info" role="status">
              {phase.message}
            </Notice>
          )}
          {phase.kind === 'error' && (
            <Notice
              tone="danger"
              role="alert"
              title="Couldn't connect"
              action={
                phase.quota ? (
                  <Link to={`/app/w/${workspaceId}/billing/plans`} className={buttonClasses('secondary', 'sm')} onClick={onClose}>
                    See plans
                  </Link>
                ) : undefined
              }
            >
              {phase.message}
            </Notice>
          )}
          {phase.kind === 'meta-error' && <MetaSignupError error={phase.error} />}
          {config.isError && (
            <Notice tone="danger" role="alert" title="Signup isn't available right now">
              {actionErrorMessage(config.error)}
            </Notice>
          )}
          {sdk.error && !blocked && (
            <Notice tone="danger" role="alert" title="Couldn't load Facebook's signup window">
              Check that your browser or an ad blocker isn't blocking connect.facebook.net, then reload the page.
            </Notice>
          )}
          <p className="text-ink-2">A Facebook window opens where you:</p>
          <ol className="ml-5 list-decimal space-y-1.5 text-ink-2">
            <li>Log in to Facebook and continue.</li>
            <li>Enter your phone number and confirm it with a code sent by SMS or voice call.</li>
            <li>Choose or create your Meta Business portfolio and WhatsApp account.</li>
            <li>Check the permissions, then click the last button. Don't close the window before that.</li>
          </ol>
          <p className="text-[13px] text-muted">
            Use a number that can receive the code and isn't on WhatsApp or the WhatsApp Business app. If it is, use another
            number, or back up your chats, delete the WhatsApp account on that number and wait a few minutes. Meta may change
            these steps, and it reviews display names, which can take some time.
          </p>
          <a
            href="https://developers.facebook.com/docs/whatsapp/embedded-signup"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-[13px] text-accent hover:underline"
          >
            About Embedded Signup on Meta's site
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
          <HelpLink slug="connect-whatsapp-number">Step-by-step guide in the Help Centre</HelpLink>
        </div>
      ) : phase.kind === 'meta' ? (
        <Waiting label="Finish the steps in the Facebook window." hint="If you don't see it, check whether your browser blocked a pop-up." />
      ) : phase.kind === 'saving' ? (
        <Waiting label="Connecting your account…" />
      ) : (
        <SetupProgress accountId={phase.accountId} phoneNumberId={phase.phoneNumberId} onClose={onClose} onRetry={() => setPhase({ kind: 'intro' })} />
      )}
    </Dialog>
  )
}

/** An error Meta showed in its own window: our advice when we know the code, else Meta's words (plain text). */
function MetaSignupError({ error }: { error: EmbeddedSignupFailed }) {
  const known = signupErrorAdvice(error.code)
  return (
    <Notice tone="danger" role="alert" title={known?.title ?? "Meta couldn't finish the signup"}>
      <p className="break-words">
        {known?.advice ?? (error.metaMessage ? `Meta's message: ${error.metaMessage}` : 'Meta reported an error in its window. Please try again.')}
      </p>
      {(error.code || error.sessionId) && (
        <p className="mt-1.5 break-words">
          If you need help, email {site.email.support} with{' '}
          {error.code && (
            <>
              error code <span className="font-mono text-ink">{error.code}</span>
            </>
          )}
          {error.code && error.sessionId && ' and '}
          {error.sessionId && (
            <>
              session ID <span className="font-mono break-all text-ink">{error.sessionId}</span>
            </>
          )}
          .
        </p>
      )}
    </Notice>
  )
}

function Waiting({ label, hint }: { label: string; hint?: string }) {
  return (
    <div role="status" className="flex flex-col items-center gap-3 py-6 text-center">
      <Spinner size="lg" label={label} />
      <p className="text-sm font-medium text-ink">{label}</p>
      {hint && <p className="text-[13px] text-muted">{hint}</p>}
    </div>
  )
}

type SetupProgressProps = { accountId: string; phoneNumberId: string; onClose: () => void; onRetry: () => void }

function SetupProgress({ accountId, phoneNumberId, onClose, onRetry }: SetupProgressProps) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const refreshed = useRef(false)
  // Set after the seller sent the two-step PIN: keep polling until Meta answers for the number.
  const [retrying, setRetrying] = useState(false)

  const account = useQuery({
    queryKey: whatsappKeys.detail(workspaceId, accountId),
    queryFn: async ({ signal }) => {
      const data = await unwrap(api.GET('/api/v1/whatsapp/accounts/{id}/', { params: { path: { id: accountId } }, signal }))
      if (!isOnboardingInProgress(data) && !refreshed.current) {
        // Refresh everything that lists numbers (inbox, campaigns, usage) once setup settles.
        refreshed.current = true
        void queryClient.invalidateQueries({ queryKey: queryKeys.workspace(workspaceId) })
      }
      return data
    },
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data || isOnboardingInProgress(data)) return 1500
      const waiting = data.phone_numbers.some((candidate) => candidate.phone_number_id === phoneNumberId && candidate.registration_status === 'pending')
      return retrying && waiting ? 1500 : false
    },
  })

  const status = account.data?.onboarding_status ?? null
  // An account can hold older numbers too: name the one chosen in Meta's window.
  const numbers = account.data?.phone_numbers ?? []
  const number =
    numbers.find((candidate) => candidate.phone_number_id === phoneNumberId) ??
    numbers.find((candidate) => candidate.registration_status === 'registered')

  const disconnected = account.data?.status === 'disconnected'
  // After the PIN was sent the account still says "failed" until the new attempt reports back.
  const waitingForPin = retrying && !disconnected && number?.registration_status === 'pending'
  const chosenRegistered = number?.phone_number_id === phoneNumberId && number.registration_status === 'registered'
  const steps = setupSteps(waitingForPin ? 'registering' : retrying && chosenRegistered ? 'completed' : status)

  if ((status === 'completed' || (retrying && chosenRegistered)) && !disconnected) {
    return (
      <div className="flex flex-col gap-4">
        <Steps steps={steps} />
        <Notice tone="success" role="status" title="WhatsApp is connected">
          {number ? `${number.display_phone_number} is ready to use.` : 'Your account is ready.'} Meta may
          still be reviewing the display name.
        </Notice>
        <Notice
          tone="warning"
          title="Next: add a payment method with Meta"
          action={
            <a
              href={WHATSAPP_MANAGER_URL}
              target="_blank"
              rel="noopener noreferrer"
              className={cn(buttonClasses('secondary', 'sm'), 'min-h-11')}
            >
              Open WhatsApp Manager
              <ExternalLink className="size-3.5" aria-hidden="true" />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          }
        >
          Under Meta's current pricing, some messages are charged. {metaFees.billedByMeta} If you have already added one, you
          don't need to do anything.
        </Notice>
        <div className="flex justify-end">
          <Button onClick={onClose}>Done</Button>
        </div>
      </div>
    )
  }

  if ((status === 'failed' && !waitingForPin) || disconnected) {
    const pinNumber = !disconnected && number && needsTwoStepPin(number) ? number : null
    return (
      <div className="flex flex-col gap-4">
        <Notice tone="danger" role="alert" title={disconnected ? 'WhatsApp was disconnected' : "Setup didn't finish"}>
          {disconnected
            ? 'The account was disconnected before setup finished. Please start again.'
            : account.data?.last_error || 'Meta returned an error while setting up the number.'}
        </Notice>
        {pinNumber && (
          <TwoStepPinForm
            number={pinNumber}
            onSubmitted={() => {
              setRetrying(true)
              void account.refetch()
            }}
          />
        )}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button onClick={onRetry}>Start again</Button>
        </div>
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-4">
      <Steps steps={steps} />
      <p role="status" className="text-[13px] text-muted">
        {account.isError
          ? `Still waiting for an update: ${actionErrorMessage(account.error)}`
          : status === 'registering' || waitingForPin
            ? 'Registering your number with the WhatsApp Cloud API…'
            : 'Connecting your WhatsApp Business Account…'}
      </p>
      <div className="flex items-center justify-between gap-3">
        <p className="text-[12.5px] text-muted">You can close this. Setup continues in the background.</p>
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      </div>
    </div>
  )
}

const stepIcons: Record<SetupStepState, typeof Check> = { done: Check, current: Circle, pending: Circle }

function Steps({ steps }: { steps: { label: string; state: SetupStepState }[] }) {
  return (
    <ol className="flex flex-col gap-2.5" aria-label="Setup progress">
      {steps.map((step) => {
        const Icon = stepIcons[step.state]
        return (
          <li key={step.label} className="flex items-center gap-3 text-sm">
            <span
              className={cn(
                'grid size-6 shrink-0 place-items-center rounded-full border',
                step.state === 'done' && 'border-accent bg-accent text-white',
                step.state === 'current' && 'border-accent text-accent',
                step.state === 'pending' && 'border-line text-muted',
              )}
            >
              {step.state === 'current' ? <Spinner size="sm" label="In progress" /> : <Icon className="size-3.5" aria-hidden="true" />}
            </span>
            <span className={cn(step.state === 'pending' ? 'text-muted' : 'text-ink')}>
              {step.label}
              <span className="sr-only">{step.state === 'done' ? ' (done)' : step.state === 'current' ? ' (in progress)' : ''}</span>
            </span>
          </li>
        )
      })}
    </ol>
  )
}
