import type { MessageTemplate, Schemas } from '../../../api/types'
import { templateVariables, type TemplateVariableValues } from '../../../components/app/whatsapp/template'
import { headerFileFormat } from '../inbox/headerFile'
import type { HeaderSource, VariableSource, VariableSourceType } from './api'

export const sourceTypeOptions: { value: VariableSourceType; label: string }[] = [
  { value: 'contact_field', label: 'Contact field' },
  { value: 'attribute', label: 'Contact attribute' },
  { value: 'static', label: 'Fixed text' },
]

export const contactFieldOptions = [
  { value: 'name', label: 'Name' },
  { value: 'phone_e164', label: 'Phone number' },
  { value: 'email', label: 'Email' },
] as const

export const contactFieldValues: readonly string[] = contactFieldOptions.map((option) => option.value)

/** Mapping as the wizard form holds it: buttons as a list so every entry has a stable form path. */
export type MappingForm = {
  /** A text header's variable, or for a picture, video or document header `{ source: 'media', value: <file id> }`. */
  header: HeaderSource | null
  body: VariableSource[]
  /** `kind` comes from the template (set by `normaliseMapping`): a copy-code button takes one fixed offer code. */
  buttons: { index: string; kind?: 'url' | 'copy_code'; source: VariableSource }[]
}

export type SampleContact = {
  name?: string
  phone_e164: string
  email?: string
  attributes?: Record<string, unknown>
}

const staticSource = (): VariableSource => ({ source: 'static', value: '', fallback: '' })
const mediaSource = (): HeaderSource => ({ source: 'media', value: '', fallback: '' })

/** The first body variable is usually a greeting, so it defaults to the contact's name. */
export function defaultBodySource(position: number): VariableSource {
  return position === 0 ? { source: 'contact_field', value: 'name', fallback: 'there' } : staticSource()
}

/** Shapes a mapping to the template's placeholders, keeping entries that already exist. */
export function normaliseMapping(template: Pick<MessageTemplate, 'components'>, current?: MappingForm): MappingForm {
  const spec = templateVariables(template)
  return {
    header: headerFileFormat(template)
      ? current?.header?.source === 'media' || (current?.header?.source === 'static' && current.header.value)
        ? current.header // a file, or a public link saved before files could be uploaded
        : mediaSource()
      : spec.header.names.length
        ? current?.header && current.header.source !== 'media'
          ? current.header
          : staticSource()
        : null,
    body: spec.body.names.map((_, i) => current?.body[i] ?? defaultBodySource(i)),
    buttons: spec.buttons.map((button) => {
      const index = String(button.index)
      const existing = current?.buttons.find((entry) => entry.index === index)
      const source = existing && (button.kind !== 'copy_code' || existing.source.source === 'static') ? existing.source : staticSource()
      return { index, kind: button.kind, source }
    }),
  }
}

export function mappingFromApi(mapping: Schemas['VariableMapping'] | undefined): MappingForm {
  return {
    header: mapping?.header ? { ...mapping.header } : null,
    body: (mapping?.body ?? []).map((source) => ({ ...source })),
    buttons: Object.entries(mapping?.buttons ?? {}).map(([index, source]) => ({ index, source: { ...source } })),
  }
}

export function mappingToApi(mapping: MappingForm): Schemas['VariableMappingRequest'] {
  return {
    header: mapping.header,
    body: mapping.body,
    buttons: Object.fromEntries(mapping.buttons.map((entry) => [entry.index, entry.source])),
  }
}

/** An attribute by key; without an exact match, ignoring case (CSV imports store keys in lower case), as the backend does. */
export function attributeValue(attributes: Record<string, unknown> | undefined, key: string): unknown {
  if (!attributes) return undefined
  if (key in attributes) return attributes[key]
  const wanted = key.trim().toLowerCase()
  const match = Object.keys(attributes).find((name) => name.trim().toLowerCase() === wanted)
  return match === undefined ? undefined : attributes[match]
}

/** The value a source produces for a contact, falling back when it's blank. */
export function resolveSource(source: VariableSource | HeaderSource, contact: SampleContact | null): string {
  if (source.source === 'media') return ''
  let value = ''
  if (source.source === 'static') {
    value = source.value
  } else if (contact) {
    if (source.source === 'contact_field') {
      const fields: Record<string, string | undefined> = { name: contact.name, phone_e164: contact.phone_e164, email: contact.email }
      value = fields[source.value] ?? ''
    } else {
      const raw = attributeValue(contact.attributes, source.value)
      value = raw === undefined || raw === null ? '' : String(raw)
    }
  }
  return value.trim() ? value : source.fallback
}

export function previewValues(mapping: MappingForm, contact: SampleContact | null): TemplateVariableValues {
  return {
    header: mapping.header && mapping.header.source !== 'media' ? [resolveSource(mapping.header, contact)] : [],
    body: mapping.body.map((source) => resolveSource(source, contact)),
    buttons: Object.fromEntries(mapping.buttons.map((entry) => [entry.index, resolveSource(entry.source, contact)])),
  }
}

/** "Contact name (fallback “there”)" for summaries. */
export function describeSource(source: VariableSource | HeaderSource): string {
  if (source.source === 'media') return source.value ? 'Uploaded file' : 'No file yet'
  if (source.source === 'static') return source.value ? `“${source.value}”` : 'Fixed text (empty)'
  const what =
    source.source === 'contact_field'
      ? `Contact ${contactFieldOptions.find((option) => option.value === source.value)?.label.toLowerCase() ?? source.value}`
      : `Attribute “${source.value}”`
  return source.fallback ? `${what} (fallback “${source.fallback}”)` : what
}
