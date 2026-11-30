import { Controller, useFormContext, useWatch, type FieldValues } from 'react-hook-form'
import { Combobox, Field, Input, Select } from '../../../../../../components/app'
import { useWorkspace } from '../../../../../../lib/workspace'
import { useTagOptions } from '../../../../campaigns/wizard/queries'
import { useMembers } from '../../../api'
import { Note, PlaceholderField, Section } from './fields'
import type { FormProps } from './MessageForms'
import { errorAt } from './useFieldError'

function useMemberOptions() {
  const { workspaceId } = useWorkspace()
  const members = useMembers(workspaceId)
  return {
    loading: members.isPending,
    options: (members.data ?? []).map((member) => ({ value: member.user.id, label: member.user.full_name || member.user.email })),
  }
}

export function TagsForm({ readOnly, remove }: FormProps & { remove: boolean }) {
  const { control } = useFormContext<FieldValues>()
  const { workspaceId } = useWorkspace()
  const tags = useTagOptions(workspaceId)
  const errors = useFormContext().formState.errors
  return (
    <Section title={remove ? 'Remove tags' : 'Add tags'}>
      <Field label="Tags" error={errorAt(errors, 'tag_ids')} required>
        <Controller
          control={control}
          name="tag_ids"
          render={({ field }) => (
            <Combobox
              multiple
              value={Array.isArray(field.value) ? field.value : []}
              onChange={field.onChange}
              options={(tags.data ?? []).map((tag) => ({ value: tag.id, label: tag.name }))}
              loading={tags.isPending}
              disabled={readOnly}
              placeholder="Choose tags"
              emptyText="No tags yet. Create them on the Contacts page."
            />
          )}
        />
      </Field>
    </Section>
  )
}

export function SetContactFieldForm({ variables, readOnly }: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const field = useWatch({ control, name: 'field' })
  const errors = useFormContext().formState.errors
  return (
    <Section title="Update contact">
      <Field label="Field">
        <Select
          options={[
            { value: 'name', label: 'Name' },
            { value: 'email', label: 'Email' },
            { value: 'attribute', label: 'An attribute' },
          ]}
          {...register('field')}
        />
      </Field>
      {field === 'attribute' && (
        <Field label="Attribute key" hint="e.g. city" error={errorAt(errors, 'key')} required>
          <Input maxLength={64} autoComplete="off" placeholder="city" {...register('key')} />
        </Field>
      )}
      <PlaceholderField name="value" label="Value" variables={variables} maxLength={1024} rows={2} readOnly={readOnly} hint="Use a variable, like {{city}}, to save an answer." />
    </Section>
  )
}

export function AssignForm(_props: FormProps) {
  const { register } = useFormContext<FieldValues>()
  const members = useMemberOptions()
  const errors = useFormContext().formState.errors
  return (
    <Section title="Assign">
      <Field label="Assign to" error={errorAt(errors, 'user_id')} required>
        <Select placeholder={members.loading ? 'Loading team…' : 'Choose a team member'} options={members.options} {...register('user_id')} />
      </Field>
    </Section>
  )
}

export function HandoverForm({ variables, readOnly }: FormProps) {
  const { register } = useFormContext<FieldValues>()
  const members = useMemberOptions()
  return (
    <Section title="Hand over">
      <Note>The flow ends and the chat waits for your team in the inbox.</Note>
      <PlaceholderField
        name="text"
        label="Message to the customer"
        hint="Optional, e.g. “Someone from our team will reply shortly.”"
        variables={variables}
        maxLength={4096}
        rows={3}
        readOnly={readOnly}
      />
      <Field label="Assign to">
        <Select placeholder="Don't assign" options={members.options} {...register('user_id')} />
      </Field>
    </Section>
  )
}
