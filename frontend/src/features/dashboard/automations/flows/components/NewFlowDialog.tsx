import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { applyApiErrorToForm } from '../../../../../api/errors'
import { Button, Dialog, Field, Input, Select, useToast } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { usePhoneNumbers } from '../../api'
import { flowKeys, flowRequests, type Flow } from '../api'

const schema = z.object({
  name: z.string().trim().min(1, 'Give the flow a name.').max(120, 'Use 120 characters or fewer.'),
  /** Empty means every number. */
  phone_number_id: z.string(),
})

type Values = z.infer<typeof schema>

type Props = { open: boolean; onOpenChange: (open: boolean) => void; flows: readonly Flow[] }

export function NewFlowDialog({ open, onOpenChange, flows }: Props) {
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="New flow"
      description="You'll draw the steps on the canvas next. A new flow starts as a draft and runs only after you publish it."
    >
      {open && <NewFlowForm flows={flows} onClose={() => onOpenChange(false)} />}
    </Dialog>
  )
}

function NewFlowForm({ flows, onClose }: { flows: readonly Flow[]; onClose: () => void }) {
  const { workspaceId } = useWorkspace()
  const phones = usePhoneNumbers(workspaceId)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { toast } = useToast()
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { name: '', phone_number_id: '' } })

  const onSubmit = handleSubmit(async (values) => {
    // New flows go last, so existing flows keep matching first.
    const priority = flows.length ? Math.max(...flows.map((flow) => flow.priority ?? 0)) + 1 : 0
    try {
      const flow = await flowRequests.create({
        name: values.name.trim(),
        phone_number_id: values.phone_number_id || null,
        priority,
        session_timeout_minutes: 1440,
      })
      queryClient.setQueryData(flowKeys.detail(workspaceId, flow.id), flow)
      void queryClient.invalidateQueries({ queryKey: flowKeys.lists(workspaceId) })
      toast({ title: 'Flow created' })
      onClose()
      navigate(`/app/w/${workspaceId}/automations/flows/${flow.id}`)
    } catch (error) {
      applyApiErrorToForm(error, setError, { fields: ['name', 'phone_number_id'] })
    }
  })

  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate className="flex flex-col gap-4">
      {errors.root?.server?.message && <Notice tone="error">{errors.root.server.message}</Notice>}
      <Field label="Flow name" error={errors.name?.message} required>
        <Input {...register('name')} maxLength={120} placeholder="Lead capture" autoComplete="off" />
      </Field>
      <Field label="Phone number" hint="The flow only starts for messages to this number." error={errors.phone_number_id?.message}>
        <Select
          {...register('phone_number_id')}
          options={[
            { value: '', label: 'All numbers' },
            ...(phones.data ?? []).map((phone) => ({ value: phone.id, label: `${phone.display_phone_number} · ${phone.verified_name}` })),
          ]}
        />
      </Field>
      <div className="-mx-5 -mb-4 mt-1 flex flex-wrap justify-end gap-2 border-t border-line-2 px-5 py-3.5">
        <Button variant="secondary" onClick={onClose} disabled={isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" loading={isSubmitting}>
          Create and open
        </Button>
      </div>
    </form>
  )
}
