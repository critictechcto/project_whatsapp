import type { MessageTemplate } from '../../../api/types'

/** A template component in Meta's format (`HEADER`, `BODY`, `FOOTER`, `BUTTONS`). */
export type TemplateComponent = {
  type: string
  format?: string
  text?: string
  add_security_recommendation?: boolean
  buttons?: TemplateButton[]
  example?: { body_text?: string[][]; header_text?: string[]; header_handle?: string[] }
}

/** `example` is a list for URL buttons and a plain string (the sample code) for COPY_CODE. */
export type TemplateButton = { type: string; text: string; url?: string; phone_number?: string; example?: string[] | string }

/** Values for a template's variables, in the order the placeholders first appear. */
export type TemplateVariableValues = {
  header: string[]
  body: string[]
  /** Button index (as string) → value for its single URL variable, or the offer code of a copy-code button. */
  buttons: Record<string, string>
}

export const emptyVariableValues: TemplateVariableValues = { header: [], body: [], buttons: {} }

const PLACEHOLDER = /\{\{\s*([\w.]+)\s*\}\}/g

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

export function templateComponents(template: Pick<MessageTemplate, 'components'>): TemplateComponent[] {
  return template.components.filter(
    (component): component is TemplateComponent => isRecord(component) && typeof component.type === 'string',
  )
}

export function findComponent(template: Pick<MessageTemplate, 'components'>, type: string): TemplateComponent | undefined {
  return templateComponents(template).find((component) => component.type.toUpperCase() === type)
}

/** Unique placeholder names in order of appearance: `"Hi {{1}}, {{2}} {{1}}"` → `["1", "2"]`. */
export function extractVariables(text: string | undefined): string[] {
  if (!text) return []
  const names: string[] = []
  for (const match of text.matchAll(PLACEHOLDER)) {
    if (!names.includes(match[1])) names.push(match[1])
  }
  return names
}

/** Replaces placeholders by position among `extractVariables(text)`. Empty values keep the placeholder. */
export function fillVariables(text: string, values: readonly string[]): string {
  const names = extractVariables(text)
  return text.replace(PLACEHOLDER, (placeholder, name: string) => {
    const value = values[names.indexOf(name)]
    return value ? value : placeholder
  })
}

/** A button that takes a value when sending: a URL button's variable, or a copy-code button's offer code. */
export type TemplateButtonVariable = {
  index: number
  kind: 'url' | 'copy_code'
  text: string
  names: string[]
  example?: string
}

export type TemplateVariableSpec = {
  header: { names: string[]; examples: string[] }
  body: { names: string[]; examples: string[] }
  buttons: TemplateButtonVariable[]
}

/** Meta's limit is 15 (limited-time offers) or 20 (coupon templates); 15 fits both, like the builder's sample code. */
export const OFFER_CODE_MAX_LENGTH = 15

/** Meta's limit for the code sent with a coupon template (limited-time offers, capped at 15, can't be sent from UpChatz). */
export const OFFER_CODE_SEND_MAX_LENGTH = 20

/** Why `value` can't be a copy-code button's offer code, or null. Mirrors the backend's `coupon_code_error`. */
export function offerCodeError(value: string | null | undefined, maxLength: number = OFFER_CODE_MAX_LENGTH): string | null {
  if (!value?.trim()) return 'Enter the offer code.'
  if (value.length > maxLength) return `The offer code can have at most ${maxLength} characters.`
  if (/\s/.test(value)) return "The offer code can't contain spaces."
  return null
}

function buttonType(button: { type?: unknown }): string {
  return typeof button.type === 'string' ? button.type.toUpperCase() : ''
}

function firstExample(example: TemplateButton['example']): string | undefined {
  return typeof example === 'string' ? example : example?.[0]
}

/**
 * An authentication template made in UpChatz has no body text until Meta writes it at approval,
 * but always takes one value: the code.
 */
function isAuthenticationTemplate(template: Pick<MessageTemplate, 'components'>): boolean {
  return (findComponent(template, 'BUTTONS')?.buttons ?? []).some((button) => buttonType(button) === 'OTP')
}

/** Which variables a template needs, with Meta's sample values when present. */
export function templateVariables(template: Pick<MessageTemplate, 'components'>): TemplateVariableSpec {
  const header = findComponent(template, 'HEADER')
  const body = findComponent(template, 'BODY')
  const buttons = findComponent(template, 'BUTTONS')?.buttons ?? []
  const bodyNames = extractVariables(body?.text)

  return {
    header: {
      names: header?.format?.toUpperCase() === 'TEXT' || !header?.format ? extractVariables(header?.text) : [],
      examples: header?.example?.header_text ?? [],
    },
    body: {
      names: bodyNames.length === 0 && isAuthenticationTemplate(template) ? ['1'] : bodyNames,
      examples: body?.example?.body_text?.[0] ?? [],
    },
    buttons: buttons.flatMap((button, index): TemplateButtonVariable[] => {
      if (buttonType(button) === 'COPY_CODE') {
        return [{ index, kind: 'copy_code', text: button.text || 'Copy offer code', names: [], example: firstExample(button.example) }]
      }
      const names = extractVariables(button.url)
      return names.length ? [{ index, kind: 'url', text: button.text, names, example: firstExample(button.example) }] : []
    }),
  }
}

const UNSUPPORTED_COMPONENTS: Record<string, string> = {
  CAROUSEL: "Carousel templates can't be sent from UpChatz yet.",
  LIMITED_TIME_OFFER: "Limited-time offer templates can't be sent from UpChatz yet.",
}
const UNSUPPORTED_BUTTONS: Record<string, string> = {
  MPM: "Multi-product templates can't be sent from UpChatz yet.",
  SPM: "Product templates can't be sent from UpChatz yet.",
  CATALOG: "Catalog templates can't be sent from UpChatz yet.",
}
const SENDABLE_HEADER_FORMATS = ['TEXT', 'IMAGE', 'VIDEO', 'DOCUMENT']

/**
 * Why a template can't be sent from UpChatz (synced carousel, limited-time offer, multi-product,
 * product or catalog templates, or a location header), or null when it can. Mirrors the backend's
 * `message_templates.services.send_problem`, which every sender checks again.
 */
export function templateSendProblem(template: Pick<MessageTemplate, 'components'> & { category?: string }): string | null {
  for (const component of templateComponents(template)) {
    const type = component.type.toUpperCase()
    if (UNSUPPORTED_COMPONENTS[type]) return UNSUPPORTED_COMPONENTS[type]
    if (type === 'HEADER' && template.category !== 'AUTHENTICATION') {
      const format = (component.format || 'TEXT').toUpperCase()
      if (format === 'LOCATION') return "Templates with a location header can't be sent from UpChatz yet."
      if (!SENDABLE_HEADER_FORMATS.includes(format)) return `Templates with a ${format.toLowerCase()} header can't be sent from UpChatz yet.`
    }
    if (type === 'BUTTONS') {
      for (const button of component.buttons ?? []) {
        const message = isRecord(button) ? UNSUPPORTED_BUTTONS[buttonType(button)] : undefined
        if (message) return message
      }
    }
  }
  return null
}

export function countVariables(spec: TemplateVariableSpec): number {
  return spec.header.names.length + spec.body.names.length + spec.buttons.length
}

/** True when every variable has a non-blank value. */
export function variablesComplete(template: Pick<MessageTemplate, 'components'>, values: TemplateVariableValues): boolean {
  const spec = templateVariables(template)
  return (
    spec.header.names.every((_, i) => values.header[i]?.trim()) &&
    spec.body.names.every((_, i) => values.body[i]?.trim()) &&
    spec.buttons.every((button) => values.buttons[String(button.index)]?.trim())
  )
}

/**
 * Maps values onto `SendMessageRequest` fields (`body_params`, `header_param`, `button_params`).
 */
export function toSendParams(values: TemplateVariableValues): {
  body_params: string[]
  header_param?: string
  button_params?: Record<string, string>
} {
  return {
    body_params: values.body,
    ...(values.header[0] ? { header_param: values.header[0] } : {}),
    ...(Object.keys(values.buttons).length ? { button_params: values.buttons } : {}),
  }
}

/** A template header in a preview, with the file chosen for it (if any). */
export type HeaderPreview = {
  format: string
  text?: string | null
  mediaUrl?: string | null
  fileName?: string | null
  fileSize?: number | null
  loading?: boolean
}

/** The file shown in a media header's preview (a picture URL, or a file name and size). */
export type HeaderFilePreview = Pick<HeaderPreview, 'mediaUrl' | 'fileName' | 'fileSize' | 'loading'>

export type PreviewMessage = {
  /**
   * `mediaUrl` shows a picture for IMAGE headers; `fileName` (and `fileSize`) label VIDEO and
   * DOCUMENT ones. `loading` while a saved file's details or picture are still on their way.
   */
  header?: HeaderPreview
  body: string
  footer?: string | null
  buttons?: { type: string; text: string }[]
}

/** Meta's preset text for an authentication template whose body text isn't synced yet. */
function bodyText(template: Pick<MessageTemplate, 'components'>, body: TemplateComponent | undefined): string {
  if (body?.text) return body.text
  if (!isAuthenticationTemplate(template)) return ''
  return body?.add_security_recommendation
    ? '*{{1}}* is your verification code. For your security, do not share this code.'
    : '*{{1}}* is your verification code.'
}

/** The offer code problem of a template's copy-code button, if it has one (null when fine or absent). */
export function offerCodeProblem(template: Pick<MessageTemplate, 'components'>, values: TemplateVariableValues): string | null {
  const button = templateVariables(template).buttons.find((entry) => entry.kind === 'copy_code')
  return button ? offerCodeError(values.buttons[String(button.index)]) : null
}

/** Builds preview content from a template and (partial) values. */
export function templatePreview(template: Pick<MessageTemplate, 'components'>, values: TemplateVariableValues = emptyVariableValues): PreviewMessage {
  const header = findComponent(template, 'HEADER')
  const body = findComponent(template, 'BODY')
  const footer = findComponent(template, 'FOOTER')
  const buttons = findComponent(template, 'BUTTONS')?.buttons ?? []

  return {
    header: header ? { format: header.format ?? 'TEXT', text: header.text ? fillVariables(header.text, values.header) : null } : undefined,
    body: fillVariables(bodyText(template, body), values.body),
    footer: footer?.text ?? null,
    buttons: buttons.map((button) => ({ type: button.type, text: button.text })),
  }
}

/** Sample values from the template's examples, for previews before the user types. */
export function exampleValues(template: Pick<MessageTemplate, 'components'>): TemplateVariableValues {
  const spec = templateVariables(template)
  return {
    header: spec.header.names.map((_, i) => spec.header.examples[i] ?? ''),
    body: spec.body.names.map((_, i) => spec.body.examples[i] ?? ''),
    buttons: Object.fromEntries(spec.buttons.map((button) => [String(button.index), button.example ?? ''])),
  }
}
