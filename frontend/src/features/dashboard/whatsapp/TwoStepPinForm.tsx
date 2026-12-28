import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api, unwrap } from '../../../api/client'
import { queryKeys } from '../../../api/queryKeys'
import { Button, Field, Input } from '../../../components/app'
import { useWorkspace } from '../../../lib/workspace'
import { useEmailVerification } from '../auth/emailVerification'
import { FormError } from '../auth/FormError'
import { HelpLink } from '../help/HelpLink'
import { actionErrorMessage } from '../settings/ui/hooks'

const SIX_DIGITS = /^\d{6}$/

type TwoStepPinFormProps = {
  number: { id: string; display_phone_number: string }
  /** Called once the retry is queued; the number shows "pending" until Meta answers. */
  onSubmitted: () => void
  onCancel?: () => void
  /** The API refused because the user's email isn't confirmed yet. */
  onNeedsVerifiedEmail?: () => void
}

/**
 * Meta refused our registration PIN (error 133005): the number already has a two-step
 * verification PIN. The seller can enter it, or turn two-step verification off and retry.
 * The PIN is only sent to the API; the browser doesn't store it.
 */
export function TwoStepPinForm({ number, onSubmitted, onCancel, onNeedsVerifiedEmail }: TwoStepPinFormProps) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const { handleRejection } = useEmailVerification()
  const [pin, setPin] = useState('')
  const [fieldError, setFieldError] = useState<string | undefined>()

  const retry = useMutation({
    mutationFn: (body: { pin?: string }) =>
      unwrap(api.POST('/api/v1/whatsapp/phone-numbers/{id}/retry-registration/', { params: { path: { id: number.id } }, body })),
    onSuccess: () => {
      setPin('')
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace(workspaceId) })
      onSubmitted()
    },
    onError: (error) => {
      if (handleRejection(error)) onNeedsVerifiedEmail?.()
    },
  })

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!SIX_DIGITS.test(pin)) {
      setFieldError('Enter the six digits of the PIN.')
      return
    }
    setFieldError(undefined)
    retry.mutate({ pin })
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-3">
      <p className="text-sm text-ink">
        {number.display_phone_number} already has a two-step verification PIN, so Meta didn't accept ours. Enter the six-digit
        PIN set for this number.
      </p>
      <Field
        label="Two-step verification PIN"
        hint="We try it once with Meta and keep it only if Meta accepts it."
        error={fieldError}
      >
        <Input
          value={pin}
          onChange={(event) => setPin(event.target.value.replace(/\D/g, '').slice(0, 6))}
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          className="max-w-40 font-mono tracking-[0.3em]"
          disabled={retry.isPending}
        />
      </Field>
      <div className="flex flex-col gap-1 text-[13px] text-muted">
        <p>
          Forgot the PIN? In WhatsApp Manager, open Account tools, then Phone numbers, choose the number and open Two-step
          verification. Turn it off, or change the PIN there. If you turned it off, retry without a PIN.
        </p>
        <HelpLink slug="setup-problems" hash="number-and-code">
          Help with the two-step PIN
        </HelpLink>
      </div>
      <FormError message={retry.isError && !retry.isPending ? actionErrorMessage(retry.error) : undefined} />
      <div className="flex flex-wrap justify-end gap-2">
        {onCancel && (
          <Button type="button" variant="secondary" onClick={onCancel} disabled={retry.isPending}>
            Cancel
          </Button>
        )}
        <Button
          type="button"
          variant="secondary"
          disabled={retry.isPending}
          onClick={() => {
            setFieldError(undefined)
            retry.mutate({})
          }}
        >
          Retry without a PIN
        </Button>
        <Button type="submit" loading={retry.isPending && Boolean(retry.variables?.pin)}>
          Register with this PIN
        </Button>
      </div>
    </form>
  )
}
