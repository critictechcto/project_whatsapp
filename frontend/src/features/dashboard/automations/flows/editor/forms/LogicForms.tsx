import { useId } from 'react'
import { Controller, useFormContext, useWatch, type FieldValues } from 'react-hook-form'
import { Link } from 'react-router'
import { Field, Input, Select, WhatsAppMessagePreview } from '../../../../../../components/app'
import { useWorkspace } from '../../../../../../lib/workspace'
import { RadioCards } from '../../../../campaigns/components/RadioCards'
import { useTagOptions } from '../../../../campaigns/wizard/queries'
import { useCollections } from '../../../api'
import { KeywordChipsInput } from '../../../components/KeywordChipsInput'
import { useFlows } from '../../api'
import { MAX_KEYWORDS, waitMinutes } from '../configSchemas'
import { BUILTIN_VARIABLES } from '../variables'
import { Note, PlaceholderField, Section, MinutesField } from './fields'
import type { FormProps } from './MessageForms'
import { errorAt } from './useFieldError'

const str = (value: unknown) => (typeof value === 'string' ? value : '')

const triggerOptions = [
  { value: 'keyword', label: 'Keyword', description: 'A customer sends one of your keywords, like “menu”.' },
  { value: 'first_inbound', label: 'First message', description: 'A customer writes with no open conversation.' },
  { value: 'new_contact', label: 'New contact', description: 'Someone messages you for the very first time.' },
  { value: 'manual', label: 'Manual only', description: 'Only a rule, another flow or a test starts it.' },
] as const

export function StartForm({ readOnly }: FormProps) {
  const { control } = useFormContext<FieldValues>()
  const trigger = str(useWatch({ control, name: 'trigger' }))
  const errors = useFormContext().formState.errors
  return (
    <Section title="Trigger">
      <Controller
        control={control}
        name="trigger"
        render={({ field }) => (
          <RadioCards legend="Start this flow when" value={field.value} onChange={field.onChange} disabled={readOnly} columns={1} options={triggerOptions} />
        )}
      />
      {trigger === 'keyword' && (
        <>
          <Controller
            control={control}
            name="keywords"
            render={({ field }) => (
              <KeywordChipsInput
                label="Keywords"
                value={Array.isArray(field.value) ? field.value : []}
                onChange={field.onChange}
                error={errorAt(errors, 'keywords')}
                hint={`Press Enter or type a comma after each keyword. Up to ${MAX_KEYWORDS}.`}
                disabled={readOnly}
                max={MAX_KEYWORDS}
                placeholder="menu"
                required
              />
            )}
          />
          <Controller
            control={control}
            name="keyword_match"
            render={({ field }) => (
              <RadioCards
                legend="Match"
                value={field.value}
                onChange={field.onChange}
                disabled={readOnly}
                columns={1}
                options={[
                  { value: 'exact', label: 'Whole message', description: 'The message is just the keyword.' },
                  { value: 'contains', label: 'Contains', description: 'The keyword appears anywhere in the message.' },
                ]}
              />
            )}
          />
        </>
      )}
      <Note>A keyword start also takes over a chat that is in another flow. Matching ignores case.</Note>
    </Section>
  )
}

const answerTypes = [
  { value: 'text', label: 'Any text' },
  { value: 'number', label: 'Number' },
  { value: 'email', label: 'Email' },
  { value: 'phone', label: 'Phone number' },
  { value: 'date', label: 'Date' },
]
const saveKinds = [
  { value: 'variable', label: 'A flow variable' },
  { value: 'contact_name', label: 'Contact name' },
  { value: 'contact_email', label: 'Contact email' },
  { value: 'attribute', label: 'A contact attribute' },
]

export function AskQuestionForm({ variables, readOnly }: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const [text, kind] = useWatch({ control, name: ['text', 'save_to.kind'] }) as [unknown, unknown]
  const errors = useFormContext().formState.errors
  return (
    <>
      <Section title="Question">
        <PlaceholderField name="text" label="Question" variables={variables} maxLength={1024} rows={3} required readOnly={readOnly} />
        <Field label="Expected answer" hint="Answers that don't fit are asked again.">
          <Select options={answerTypes} {...register('answer_type')} />
        </Field>
      </Section>
      <Section title="Save the answer">
        <Field label="Save to">
          <Select options={saveKinds} {...register('save_to.kind')} />
        </Field>
        {(kind === 'variable' || kind === 'attribute') && (
          <Field
            label={kind === 'variable' ? 'Variable name' : 'Attribute key'}
            hint={kind === 'variable' ? 'Lowercase, e.g. city. Later steps use it as {{city}}.' : 'Saved on the contact, e.g. city.'}
            error={errorAt(errors, 'save_to.key')}
            required
          >
            <Input maxLength={kind === 'variable' ? 40 : 64} autoComplete="off" placeholder="city" {...register('save_to.key')} />
          </Field>
        )}
      </Section>
      <Section title="Retries and timeout">
        <Field label="Retries" hint="How many times to ask again before the “Invalid answer” path." error={errorAt(errors, 'retries')}>
          <Input type="number" min={0} max={5} step={1} inputMode="numeric" className="max-w-24" {...register('retries', { valueAsNumber: true })} />
        </Field>
        <PlaceholderField
          name="retry_text"
          label="Message when the answer doesn't fit"
          hint="Leave empty for a default message."
          variables={variables}
          maxLength={1024}
          rows={2}
          readOnly={readOnly}
        />
        <MinutesField name="timeout_minutes" label="Stop waiting after (minutes)" hint="Optional. Adds a “Timed out” path." />
      </Section>
      <div role="group" aria-label="WhatsApp preview">
        <WhatsAppMessagePreview message={{ body: str(text) || 'Your question appears here.' }} />
      </div>
    </>
  )
}

const conditionTests = [
  { value: 'reply_contains', label: 'The reply contains a word' },
  { value: 'variable_equals', label: 'A variable equals' },
  { value: 'variable_contains', label: 'A variable contains' },
  { value: 'variable_empty', label: 'A variable is empty' },
  { value: 'has_tag', label: 'The contact has a tag' },
  { value: 'business_hours', label: "It's within business hours" },
]

export function ConditionForm({ readOnly, flowVariables }: FormProps & { flowVariables: readonly string[] }) {
  const { control, register } = useFormContext<FieldValues>()
  const { workspaceId } = useWorkspace()
  const test = str(useWatch({ control, name: 'test' }))
  const tags = useTagOptions(workspaceId)
  const errors = useFormContext().formState.errors
  const listId = useId()
  return (
    <Section title="Check">
      <Field label="Go to “Yes” when">
        <Select options={conditionTests} {...register('test')} />
      </Field>
      {test === 'reply_contains' && (
        <Controller
          control={control}
          name="values"
          render={({ field }) => (
            <KeywordChipsInput
              label="Words"
              itemName="word"
              value={Array.isArray(field.value) ? field.value : []}
              onChange={field.onChange}
              error={errorAt(errors, 'values')}
              hint="Any of these, as whole words. Case doesn't matter. Up to 20."
              disabled={readOnly}
              max={20}
              placeholder="yes"
              required
            />
          )}
        />
      )}
      {test.startsWith('variable_') && (
        <>
          <Field label="Variable" hint="A variable saved by a question, or contact.name, last_reply…" error={errorAt(errors, 'variable')} required>
            <Input list={listId} autoComplete="off" placeholder="city" {...register('variable')} />
          </Field>
          <datalist id={listId}>
            {[...flowVariables, ...BUILTIN_VARIABLES].map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </>
      )}
      {(test === 'variable_equals' || test === 'variable_contains') && (
        <Field label="Value" hint="Case doesn't matter." error={errorAt(errors, 'value')}>
          <Input maxLength={256} autoComplete="off" {...register('value')} />
        </Field>
      )}
      {test === 'has_tag' && (
        <Field label="Tag" error={errorAt(errors, 'tag_id')} required>
          <Select
            placeholder={tags.isPending ? 'Loading tags…' : 'Choose a tag'}
            options={(tags.data ?? []).map((tag) => ({ value: tag.id, label: tag.name }))}
            {...register('tag_id')}
          />
        </Field>
      )}
      {test === 'business_hours' && (
        <Note>
          Uses your{' '}
          <Link to={`/app/w/${workspaceId}/automations/business-hours`} className="text-accent-2 underline underline-offset-4">
            business hours
          </Link>
          .
        </Note>
      )}
    </Section>
  )
}

export function WaitForm(_props: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const [amount, unit] = useWatch({ control, name: ['amount', 'unit'] }) as [unknown, unknown]
  const errors = useFormContext().formState.errors
  const long = waitMinutes({ amount, unit }) >= 24 * 60
  return (
    <Section title="Wait">
      <div className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)] gap-3">
        <Field label="For" error={errorAt(errors, 'amount')} required>
          <Input type="number" min={1} step={1} inputMode="numeric" {...register('amount', { valueAsNumber: true })} />
        </Field>
        <Field label="Unit">
          <Select
            options={[
              { value: 'minutes', label: 'Minutes' },
              { value: 'hours', label: 'Hours' },
              { value: 'days', label: 'Days' },
            ]}
            {...register('unit')}
          />
        </Field>
      </div>
      <Note>Up to 30 days in total.</Note>
      {long && (
        <p className="rounded-lg border border-amber/25 bg-amber-soft/70 px-3 py-2 text-[13px] text-amber">
          After 24 hours without a customer message, WhatsApp only delivers templates. Use Send template after this wait.
        </p>
      )}
    </Section>
  )
}

export function GoToFlowForm({ flowId }: FormProps & { flowId: string }) {
  const { register } = useFormContext<FieldValues>()
  const { workspaceId } = useWorkspace()
  const flows = useFlows(workspaceId)
  const errors = useFormContext().formState.errors
  const options = (flows.data ?? []).filter((flow) => flow.id !== flowId).map((flow) => ({ value: flow.id, label: flow.status === 'active' ? flow.name : `${flow.name} (not active)` }))
  return (
    <Section title="Next flow">
      <Field label="Flow" hint="Ends this flow and starts the other flow's published version." error={errorAt(errors, 'flow_id')} required>
        <Select placeholder={flows.isPending ? 'Loading flows…' : 'Choose a flow'} options={options} {...register('flow_id')} />
      </Field>
    </Section>
  )
}

export function SendStoreForm({ readOnly }: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const { workspaceId } = useWorkspace()
  const kind = str(useWatch({ control, name: 'kind' }))
  const collections = useCollections(workspaceId, kind === 'collection')
  const errors = useFormContext().formState.errors
  return (
    <Section title="Store">
      <Controller
        control={control}
        name="kind"
        render={({ field }) => (
          <RadioCards
            legend="Send"
            value={field.value}
            onChange={field.onChange}
            disabled={readOnly}
            columns={1}
            options={[
              { value: 'shop_menu', label: 'Shop menu', description: 'Shop now, My orders and Talk to us buttons.' },
              { value: 'catalog', label: 'Catalog', description: 'Your products to browse and add to a cart.' },
              { value: 'collection', label: 'A collection', description: 'The products of one collection as a list.' },
            ]}
          />
        )}
      />
      {kind === 'collection' && (
        <Field label="Collection" error={errorAt(errors, 'collection_id')} required>
          <Select
            placeholder={collections.isPending ? 'Loading collections…' : 'Choose a collection'}
            options={(collections.data ?? []).map((collection) => ({ value: collection.id, label: collection.name }))}
            {...register('collection_id')}
          />
        </Field>
      )}
      <Note>The flow ends here and the shop bot takes over. Needs your store turned on.</Note>
    </Section>
  )
}

export function EndForm() {
  return (
    <Section title="End">
      <Note>The flow ends here. The next message from the customer can start a flow or a rule again.</Note>
    </Section>
  )
}
