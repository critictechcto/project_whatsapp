import type { ReactNode } from 'react'
import { Controller, useFormContext, useWatch, type FieldValues } from 'react-hook-form'
import {
  Field,
  Input,
  InteractiveMessagePreview,
  Select,
  Textarea,
  TemplatePicker,
  templateVariables,
  WhatsAppMessagePreview,
} from '../../../../../../components/app'
import { useWorkspace } from '../../../../../../lib/workspace'
import { VariableSourceFields } from '../../../../campaigns/components/VariableSourceFields'
import { defaultBodySource } from '../../../../campaigns/variables'
import { useTemplate } from '../../../../campaigns/wizard/queries'
import { nextOptionId } from '../ids'
import { DEFAULT_NO_LABEL, DEFAULT_YES_LABEL } from '../nodeTypes'
import { MinutesField, Note, OptionsEditor, PlaceholderField, Section, type OptionItem } from './fields'
import { errorAt, useFieldError } from './useFieldError'

export type FormProps = { variables: readonly string[]; readOnly: boolean }

function Preview({ children }: { children: ReactNode }) {
  return (
    <div role="group" aria-label="WhatsApp preview">
      {children}
    </div>
  )
}

const str = (value: unknown) => (typeof value === 'string' ? value : '')

export function SendMessageForm({ variables, readOnly }: FormProps) {
  const { register, control } = useFormContext<FieldValues>()
  const [text, mediaUrl, mediaType] = useWatch({ control, name: ['text', 'media_url', 'media_type'] }) as [unknown, unknown, unknown]
  const urlError = useFieldError('media_url')
  const typeError = useFieldError('media_type')
  const filenameError = useFieldError('filename')
  const hasMedia = Boolean(str(mediaUrl).trim())
  return (
    <>
      <Section title="Message">
        <PlaceholderField name="text" label="Text" variables={variables} maxLength={4096} rows={5} readOnly={readOnly} hint="WhatsApp formatting works: *bold*, _italic_." />
      </Section>
      <Section title="Image or document">
        <Field label="Link" hint="Optional. A public https:// link to the file." error={urlError}>
          <Input type="url" inputMode="url" placeholder="https://" autoComplete="off" {...register('media_url')} />
        </Field>
        {hasMedia && (
          <Field label="File type" error={typeError} required>
            <Select
              placeholder="Choose"
              options={[
                { value: 'image', label: 'Image' },
                { value: 'document', label: 'Document (PDF)' },
              ]}
              {...register('media_type', { setValueAs: (value: unknown) => (value ? value : null) })}
            />
          </Field>
        )}
        {hasMedia && mediaType === 'document' && (
          <Field label="File name" hint="Shown to the customer, e.g. price-list.pdf." error={filenameError}>
            <Input maxLength={240} autoComplete="off" {...register('filename')} />
          </Field>
        )}
      </Section>
      <Preview>
        <WhatsAppMessagePreview
          message={{ body: str(text) || (hasMedia ? '' : 'Your message appears here.'), header: hasMedia ? { format: mediaType === 'document' ? 'DOCUMENT' : 'IMAGE' } : undefined }}
        />
      </Preview>
    </>
  )
}

function InteractiveCommon({ variables, readOnly }: FormProps) {
  const { register } = useFormContext<FieldValues>()
  const headerError = useFieldError('header')
  const footerError = useFieldError('footer')
  return (
    <>
      <PlaceholderField name="text" label="Message" variables={variables} maxLength={1024} rows={4} required readOnly={readOnly} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Header" hint="Optional." error={headerError}>
          <Input maxLength={60} autoComplete="off" {...register('header')} />
        </Field>
        <Field label="Footer" hint="Optional." error={footerError}>
          <Input maxLength={60} autoComplete="off" {...register('footer')} />
        </Field>
      </div>
    </>
  )
}

export function SendButtonsForm(props: FormProps) {
  const { control } = useFormContext<FieldValues>()
  const [text, header, footer, buttons] = useWatch({ control, name: ['text', 'header', 'footer', 'buttons'] }) as [unknown, unknown, unknown, OptionItem[] | undefined]
  return (
    <>
      <Section title="Message">
        <InteractiveCommon {...props} />
      </Section>
      <Section title="Buttons">
        <OptionsEditor name="buttons" noun="button" max={3} titleMax={20} readOnly={props.readOnly} newId={(items) => nextOptionId('button', items)} />
        <Note>If the customer types something else, the “Anything else” path runs. If it isn't connected, the message is sent again (up to twice).</Note>
      </Section>
      <Section title="If there's no reply">
        <MinutesField name="no_reply_minutes" label="Wait for a reply (minutes)" hint="Optional. Adds a “No reply” path." />
      </Section>
      <Preview>
        <InteractiveMessagePreview
          message={{
            type: 'button',
            header: str(header).trim() ? { type: 'text', text: str(header) } : undefined,
            body: { text: str(text) || 'Your message appears here.' },
            footer: str(footer).trim() ? { text: str(footer) } : undefined,
            action: { buttons: (buttons ?? []).map((button, index) => ({ type: 'reply', reply: { id: button.id, title: button.title || `Button ${index + 1}` } })) },
          }}
        />
      </Preview>
    </>
  )
}

export function SendListForm(props: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const [text, header, footer, label, rows] = useWatch({ control, name: ['text', 'header', 'footer', 'button_label', 'rows'] }) as [
    unknown,
    unknown,
    unknown,
    unknown,
    OptionItem[] | undefined,
  ]
  const labelError = useFieldError('button_label')
  return (
    <>
      <Section title="Message">
        <InteractiveCommon {...props} />
        <Field label="Menu button" hint="Opens the list, e.g. “View options”." error={labelError} required>
          <Input maxLength={20} autoComplete="off" {...register('button_label')} />
        </Field>
      </Section>
      <Section title="Options">
        <OptionsEditor name="rows" noun="option" max={10} titleMax={24} descriptionMax={72} readOnly={props.readOnly} newId={(items) => nextOptionId('row', items)} />
      </Section>
      <Section title="If there's no reply">
        <MinutesField name="no_reply_minutes" label="Wait for a reply (minutes)" hint="Optional. Adds a “No reply” path." />
      </Section>
      <Preview>
        <InteractiveMessagePreview
          message={{
            type: 'list',
            header: str(header).trim() ? { type: 'text', text: str(header) } : undefined,
            body: { text: str(text) || 'Your message appears here.' },
            footer: str(footer).trim() ? { text: str(footer) } : undefined,
            action: {
              button: str(label) || 'Choose',
              sections: [{ rows: (rows ?? []).map((row, index) => ({ id: row.id, title: row.title || `Option ${index + 1}`, description: row.description || undefined })) }],
            },
          }}
        />
      </Preview>
    </>
  )
}

export function OptInForm({ readOnly }: FormProps) {
  const { control, register } = useFormContext<FieldValues>()
  const [text, yes, no] = useWatch({ control, name: ['text', 'yes_label', 'no_label'] }) as [unknown, unknown, unknown]
  const errors = useFormContext().formState.errors
  return (
    <>
      <Section title="Question">
        <Note>A tap on the first button records a marketing opt-in on the contact (source: WhatsApp button).</Note>
        <Field label="Question" error={errorAt(errors, 'text')} required>
          <Textarea rows={3} maxLength={1024} readOnly={readOnly} {...register('text')} />
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Opt-in button" error={errorAt(errors, 'yes_label')} required>
            <Input maxLength={20} {...register('yes_label')} />
          </Field>
          <Field label="Decline button" error={errorAt(errors, 'no_label')} required>
            <Input maxLength={20} {...register('no_label')} />
          </Field>
        </div>
        <Field label="Reply after opting in" hint="Optional." error={errorAt(errors, 'confirmation_text')}>
          <Textarea rows={2} maxLength={4096} {...register('confirmation_text')} />
        </Field>
        <Field label="Reply after declining" hint="Optional." error={errorAt(errors, 'decline_text')}>
          <Textarea rows={2} maxLength={4096} {...register('decline_text')} />
        </Field>
      </Section>
      <Section title="If there's no reply">
        <MinutesField name="no_reply_minutes" label="Wait for a reply (minutes)" hint="Optional. Adds a “No reply” path." />
      </Section>
      <Preview>
        <InteractiveMessagePreview
          message={{
            type: 'button',
            body: { text: str(text) || 'Your question appears here.' },
            action: {
              buttons: [
                { type: 'reply', reply: { id: 'yes', title: str(yes) || DEFAULT_YES_LABEL } },
                { type: 'reply', reply: { id: 'no', title: str(no) || DEFAULT_NO_LABEL } },
              ],
            },
          }}
        />
      </Preview>
    </>
  )
}

export function SendTemplateForm({ readOnly }: FormProps) {
  const { control, setValue } = useFormContext<FieldValues>()
  const { workspaceId } = useWorkspace()
  const templateId = str(useWatch({ control, name: 'template_id' }))
  const template = useTemplate(workspaceId, templateId || undefined)
  const errors = useFormContext().formState.errors
  const names = template.data ? templateVariables(template.data).body.names : []
  return (
    <Section title="Template">
      <Field label="Template" hint="Approved templates reach the customer even after the 24-hour window." error={errorAt(errors, 'template_id')} required>
        <TemplatePicker
          value={templateId || null}
          disabled={readOnly}
          onChange={(selected) => {
            setValue('template_id', selected?.id ?? '', { shouldDirty: true, shouldValidate: true })
            setValue('body_params', selected ? templateVariables(selected).body.names.map((_, position) => defaultBodySource(position)) : [], {
              shouldDirty: true,
            })
          }}
        />
      </Field>
      {names.map((name, position) => (
        <Controller
          key={name}
          control={control}
          name={`body_params.${position}`}
          render={({ field }) => (
            <VariableSourceFields
              label={`Body {{${name}}}`}
              value={field.value}
              onChange={field.onChange}
              disabled={readOnly}
              errors={{ value: errorAt(errors, `body_params.${position}.value`), fallback: errorAt(errors, `body_params.${position}.fallback`) }}
            />
          )}
        />
      ))}
      <Note>Fixed text can use flow variables, like {'{{city}}'}. If the template can't be sent, the “Failed” path runs.</Note>
    </Section>
  )
}
