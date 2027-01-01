import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import { applyApiErrorToForm, isApiError } from '../../../../api/errors'
import { Button, Dialog, Field, Input } from '../../../../components/app'
import { useWorkspace } from '../../../../lib/workspace'
import { FormError } from '../../auth/FormError'
import { CopyButton } from '../../store/components/CopyButton'
import { createApiKey, developerKeys } from '../queries'

const schema = z.object({
  name: z
    .string()
    .trim()
    .min(1, 'Give the key a name, such as Website.')
    .max(80, 'Use 80 characters or fewer.'),
})
type Values = z.infer<typeof schema>

type CreateKeyDialogProps = { open: boolean; onOpenChange: (open: boolean) => void }

/**
 * Creates a key and shows it once. The full key lives only in this dialog's state (never
 * localStorage, the query cache or analytics) and is dropped when the dialog closes.
 */
export function CreateKeyDialog({ open, onOpenChange }: CreateKeyDialogProps) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const [created, setCreated] = useState<{ name: string; key: string } | null>(null)
  const keyRef = useRef<HTMLElement>(null)

  // The submit button goes away when the key appears: move focus to the key, inside the dialog.
  useEffect(() => {
    if (created) keyRef.current?.focus()
  }, [created])
  const {
    register,
    handleSubmit,
    reset,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { name: '' } })

  const close = (next: boolean) => {
    if (isSubmitting) return
    if (!next) {
      setCreated(null)
      reset()
    }
    onOpenChange(next)
  }

  const onSubmit = handleSubmit(async (values) => {
    try {
      const result = await createApiKey(values.name)
      setCreated({ name: result.name, key: result.key })
      await queryClient.invalidateQueries({ queryKey: developerKeys.custom(workspaceId, 'keys') })
    } catch (error) {
      if (isApiError(error, 'api_key_limit')) setError('root.server', { message: error.message })
      else applyApiErrorToForm(error, setError, { fields: ['name'] })
    }
  })

  // One dialog for both steps, so focus stays inside it when the key appears. While the key is
  // shown it can't be dismissed by Escape, an outside click or a close button: only by
  // "I’ve saved the key".
  return (
    <Dialog
      open={open}
      onOpenChange={created ? () => undefined : close}
      dismissible={!created && !isSubmitting}
      title={created ? `Your new key: ${created.name}` : 'Create an API key'}
      description={
        created
          ? "Copy it now and put it in your website's server settings. UpChatz shows it only this once."
          : 'Name it after where you will use it, so you can tell keys apart later.'
      }
      footer={
        created ? (
          <Button onClick={() => close(false)}>I’ve saved the key</Button>
        ) : (
          <>
            <Button variant="secondary" disabled={isSubmitting} onClick={() => close(false)}>
              Cancel
            </Button>
            <Button type="submit" form="create-api-key" loading={isSubmitting}>
              Create key
            </Button>
          </>
        )
      }
    >
      {created ? (
        <div className="flex flex-col gap-4">
          <div className="flex items-start gap-2 rounded-lg border border-amber/30 bg-amber-soft px-3 py-2.5 text-[13px] text-ink">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-amber" aria-hidden="true" />
            <p>
              Keep it secret, like a password. Use it only on your server, never in a web page or a phone app. If it
              leaks, cancel it here and create a new one.
            </p>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <code
              ref={keyRef}
              tabIndex={-1}
              aria-label="Your new API key"
              className="min-w-0 flex-1 select-all break-all rounded-lg border border-line bg-paper px-3 py-2.5 font-mono text-[13px] text-ink outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {created.key}
            </code>
            <CopyButton value={created.key} label="Copy key" aria-label="Copy the API key" size="md" />
          </div>
        </div>
      ) : (
        <form id="create-api-key" onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
          <FormError message={errors.root?.server?.message} />
          <Field label="Key name" hint="For example: Website, or Shop app server." error={errors.name?.message} required>
            <Input autoComplete="off" maxLength={80} placeholder="Website" {...register('name')} />
          </Field>
        </form>
      )}
    </Dialog>
  )
}
