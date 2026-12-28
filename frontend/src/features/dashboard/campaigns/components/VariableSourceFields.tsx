import { useId } from 'react'
import { Field, Input, Select } from '../../../../components/app'
import { useWorkspace } from '../../../../lib/workspace'
import type { VariableSource, VariableSourceType } from '../api'
import { contactFieldOptions, sourceTypeOptions } from '../variables'
import { useAttributeKeys } from '../wizard/queries'

type VariableSourceFieldsProps = {
  /** Legend, e.g. "Body {{1}}". */
  label: string
  value: VariableSource | null | undefined
  onChange: (value: VariableSource) => void
  errors?: { value?: string; fallback?: string }
  /** Sample value from the template, shown as a placeholder for fixed text. */
  example?: string
  disabled?: boolean
}

/** Where one template variable gets its value: a contact field, a contact attribute or fixed text, plus a fallback. */
export function VariableSourceFields({ label, value, onChange, errors = {}, example, disabled }: VariableSourceFieldsProps) {
  const current: VariableSource = value ?? { source: 'static', value: '', fallback: '' }

  const changeSource = (source: VariableSourceType) => {
    onChange({ source, value: source === 'contact_field' ? 'name' : '', fallback: current.fallback })
  }

  return (
    <fieldset disabled={disabled} className="rounded-lg border border-line-2 bg-card px-3.5 pb-3.5 pt-1">
      <legend className="px-1 font-mono text-[12px] text-ink">{label}</legend>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Source">
          <Select
            value={current.source}
            options={sourceTypeOptions}
            onChange={(event) => changeSource(event.target.value as VariableSourceType)}
          />
        </Field>

        {current.source === 'contact_field' && (
          <Field label="Field" error={errors.value} required>
            <Select
              value={current.value}
              options={contactFieldOptions}
              onChange={(event) => onChange({ ...current, value: event.target.value })}
            />
          </Field>
        )}
        {current.source === 'attribute' && (
          <AttributeKeyField value={current.value} error={errors.value} onChange={(key) => onChange({ ...current, value: key })} />
        )}
        {current.source === 'static' && (
          <Field label="Text" error={errors.value} required className="sm:col-span-2">
            <Input value={current.value} placeholder={example} onChange={(event) => onChange({ ...current, value: event.target.value })} />
          </Field>
        )}

        {current.source !== 'static' && (
          <Field label="Fallback" error={errors.fallback} required>
            <Input
              value={current.fallback}
              placeholder="Used when the contact has no value"
              onChange={(event) => onChange({ ...current, fallback: event.target.value })}
            />
          </Field>
        )}
      </div>
    </fieldset>
  )
}

/**
 * The attribute key, picked from the keys the workspace's contacts use (a typed key still works).
 * Keys match without regard to case, as they do when sending.
 */
function AttributeKeyField({ value, error, onChange }: { value: string; error?: string; onChange: (key: string) => void }) {
  const { workspaceId } = useWorkspace()
  const listId = useId()
  const keys = useAttributeKeys(workspaceId)
  const known = keys.data ?? []
  const typed = value.trim().toLowerCase()
  const unknown = Boolean(typed) && keys.isSuccess && !known.some((key) => key.trim().toLowerCase() === typed)
  const hint = keys.isSuccess
    ? known.length === 0
      ? 'No contact has attributes yet. Import contacts with extra columns to add some.'
      : unknown
        ? 'No contact has this attribute yet, so everyone gets the fallback.'
        : 'Pick a key your contacts have, or type one.'
    : undefined

  return (
    <Field label="Attribute key" error={error} hint={hint} required>
      <Input value={value} placeholder={known[0] ?? 'city'} list={listId} autoComplete="off" onChange={(event) => onChange(event.target.value)} />
      <datalist id={listId}>
        {known.map((key) => (
          <option key={key} value={key} />
        ))}
      </datalist>
    </Field>
  )
}
