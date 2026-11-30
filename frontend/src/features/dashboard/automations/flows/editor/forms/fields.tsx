import { Braces, Plus, X } from 'lucide-react'
import { useRef, type ReactNode } from 'react'
import { useFormContext, useWatch, type FieldValues } from 'react-hook-form'
import { Button, DropdownMenu, Field, Input, Textarea, type MenuEntry } from '../../../../../../components/app'
import { ATTRIBUTE_PREFIX, BUILTIN_VARIABLES, builtinLabels, insertPlaceholder } from '../variables'
import { errorAt, useFieldError } from './useFieldError'

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3 border-t border-line-2 pt-4 first:border-t-0 first:pt-0">
      <h3 className="font-mono text-[12px] uppercase tracking-[0.12em] text-muted">{title}</h3>
      {children}
    </section>
  )
}

/** A menu that inserts `{{variable}}` placeholders: flow variables saved earlier, then built-ins. */
export function VariableMenu({ variables, onInsert, disabled }: { variables: readonly string[]; onInsert: (name: string) => void; disabled?: boolean }) {
  const items: MenuEntry[] = [
    ...(variables.length
      ? [
          { type: 'label' as const, id: 'saved', label: 'Saved earlier in this flow' },
          ...variables.map((name) => ({ id: `var-${name}`, label: `{{${name}}}`, onSelect: () => onInsert(name) })),
          { type: 'separator' as const, id: 'sep' },
        ]
      : []),
    { type: 'label', id: 'contact', label: 'Contact and chat' },
    ...BUILTIN_VARIABLES.map((name) => ({ id: name, label: `${builtinLabels[name]} · {{${name}}}`, onSelect: () => onInsert(name) })),
    { id: 'attr', label: 'Contact attribute · {{attr.key}}', onSelect: () => onInsert(ATTRIBUTE_PREFIX) },
  ]
  if (disabled) return null
  return (
    <DropdownMenu
      trigger={
        <>
          <Braces className="size-3.5" aria-hidden="true" />
          Insert variable
        </>
      }
      triggerSize="sm"
      triggerVariant="ghost"
      triggerClassName="text-accent-2"
      items={items}
    />
  )
}

type PlaceholderFieldProps = {
  name: string
  label: string
  variables: readonly string[]
  maxLength: number
  rows?: number
  required?: boolean
  hint?: ReactNode
  placeholder?: string
  readOnly?: boolean
  /** Single-line input instead of a textarea. */
  singleLine?: boolean
}

/** A text field that takes `{{variable}}` placeholders, with an insert menu that writes at the caret. */
export function PlaceholderField({ name, label, variables, maxLength, rows = 4, required, hint, placeholder, readOnly, singleLine }: PlaceholderFieldProps) {
  const { register, setValue, getValues } = useFormContext()
  const error = useFieldError(name)
  const element = useRef<HTMLTextAreaElement | HTMLInputElement | null>(null)
  const { ref, ...field } = register(name)

  const insert = (variable: string) => {
    const current = String(getValues(name) ?? '')
    const target = element.current
    const { text, caret } = insertPlaceholder(current, variable, target?.selectionStart ?? current.length, target?.selectionEnd ?? current.length)
    setValue(name, text, { shouldDirty: true, shouldValidate: true })
    window.requestAnimationFrame(() => {
      target?.focus()
      target?.setSelectionRange(caret, caret)
    })
  }

  return (
    <div className="flex flex-col gap-1">
      <Field label={label} hint={hint} error={error} required={required}>
        {singleLine ? (
          <Input
            {...field}
            ref={(node) => {
              ref(node)
              element.current = node
            }}
            maxLength={maxLength}
            placeholder={placeholder}
            autoComplete="off"
          />
        ) : (
          <Textarea
            {...field}
            ref={(node) => {
              ref(node)
              element.current = node
            }}
            rows={rows}
            maxLength={maxLength}
            placeholder={placeholder}
          />
        )}
      </Field>
      <div className="-mt-0.5 flex justify-end">
        <VariableMenu variables={variables} onInsert={insert} disabled={readOnly} />
      </div>
    </div>
  )
}

/** Minutes, or empty for none (stored as null). */
export function MinutesField({ name, label, hint }: { name: string; label: string; hint?: ReactNode }) {
  const { register } = useFormContext()
  const error = useFieldError(name)
  return (
    <Field label={label} hint={hint} error={error}>
      <Input
        type="number"
        min={1}
        max={10080}
        step={1}
        inputMode="numeric"
        className="max-w-36"
        placeholder="Off"
        {...register(name, { setValueAs: (value: unknown) => (value === '' || value === null || value === undefined ? null : Number(value)) })}
      />
    </Field>
  )
}

export type OptionItem = { id: string; title: string; description?: string }

type OptionsEditorProps = {
  name: 'buttons' | 'rows'
  noun: string
  max: number
  titleMax: number
  descriptionMax?: number
  readOnly?: boolean
  newId: (existing: readonly OptionItem[]) => string
}

/** Buttons or list rows: one title (and description) per option, each with its own output on the canvas. */
export function OptionsEditor({ name, noun, max, titleMax, descriptionMax, readOnly, newId }: OptionsEditorProps) {
  const { control, setValue } = useFormContext<FieldValues>()
  const value = useWatch({ control, name }) as OptionItem[] | undefined
  const items = value ?? []
  const listError = useFieldError(name)
  const errors = useFormContext().formState.errors
  const itemError = (index: number, key: string) => errorAt(errors, `${name}.${index}.${key}`)
  const update = (next: OptionItem[]) => setValue(name, next, { shouldDirty: true, shouldValidate: true })
  const capitalised = noun.charAt(0).toUpperCase() + noun.slice(1)

  return (
    <fieldset className="flex flex-col gap-3">
      <legend className="mb-1.5 text-[13px] font-medium text-ink">
        {capitalised}s <span className="font-normal text-muted">(each gets its own path)</span>
      </legend>
      <ol className="flex flex-col gap-2.5">
        {items.map((item, index) => (
          <li key={item.id} className="rounded-lg border border-line-2 bg-paper/60 p-2.5">
            <div className="flex items-start gap-2">
              <div className="flex min-w-0 flex-1 flex-col gap-2">
                <Field label={`${capitalised} ${index + 1}`} error={itemError(index, 'title')} required>
                  <Input
                    value={item.title}
                    maxLength={titleMax}
                    autoComplete="off"
                    onChange={(event) => update(items.map((other, i) => (i === index ? { ...other, title: event.target.value } : other)))}
                  />
                </Field>
                {descriptionMax !== undefined && (
                  <Field label="Description" error={itemError(index, 'description')}>
                    <Input
                      value={item.description ?? ''}
                      maxLength={descriptionMax}
                      autoComplete="off"
                      onChange={(event) => update(items.map((other, i) => (i === index ? { ...other, description: event.target.value } : other)))}
                    />
                  </Field>
                )}
              </div>
              {!readOnly && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="mt-6"
                  aria-label={`Remove ${noun} ${index + 1}`}
                  icon={<X className="size-4" aria-hidden="true" />}
                  disabled={items.length <= 1}
                  onClick={() => update(items.filter((_, i) => i !== index))}
                />
              )}
            </div>
          </li>
        ))}
      </ol>
      {listError && <p className="text-[13px] text-signal">{listError}</p>}
      {!readOnly && (
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            icon={<Plus className="size-4" aria-hidden="true" />}
            disabled={items.length >= max}
            onClick={() => update([...items, { id: newId(items), title: '', ...(descriptionMax !== undefined ? { description: '' } : {}) }])}
          >
            Add {noun}
          </Button>
          <span className="text-[12px] text-muted">
            {items.length} of {max}
          </span>
        </div>
      )}
    </fieldset>
  )
}

export function Note({ children }: { children: ReactNode }) {
  return <p className="text-[13px] leading-relaxed text-muted">{children}</p>
}
