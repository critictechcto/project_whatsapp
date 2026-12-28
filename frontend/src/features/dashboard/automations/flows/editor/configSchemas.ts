/**
 * zod schemas of each node type's config (docs/contracts/flows.md, "Node types"). The inspector
 * forms validate with them and the canvas uses them for its light client-side checks; the
 * server's publish checks stay the source of truth.
 */
import { z } from 'zod'
import { offerCodeError } from '../../../../../components/app/whatsapp/template'
import { variableSourceSchema } from '../../../campaigns/wizardSchema'
import type { FlowNodeType } from '../api'
import { ID_PATTERN } from './ids'
import { defaultConfig, MAX_CAPTION, MEDIA_KINDS, type NodeConfig } from './nodeTypes'
import { VARIABLE_NAME_PATTERN } from './variables'

export const MAX_KEYWORDS = 50
export const MAX_TIMER_MINUTES = 10080
export const MAX_WAIT_MINUTES = 30 * 24 * 60
const fmt = (n: number) => n.toLocaleString('en-IN')

const text = (max: number, required: string | null) =>
  required
    ? z.string().trim().min(1, required).max(max, `Use ${fmt(max)} characters or fewer.`)
    : z.string().max(max, `Use ${fmt(max)} characters or fewer.`)
const optionalText = (max: number) => z.string().max(max, `Use ${fmt(max)} characters or fewer.`)
const timer = (label: string) =>
  z
    .number({ error: `Enter ${label} in minutes.` })
    .int('Use whole minutes.')
    .min(1, 'Use at least 1 minute.')
    .max(MAX_TIMER_MINUTES, `Use at most ${fmt(MAX_TIMER_MINUTES)} minutes (7 days).`)
    .nullable()

const optionId = z.string().regex(ID_PATTERN, 'Use letters, digits, _ or -.')

function uniqueTitles(items: readonly { title: string }[], ctx: z.RefinementCtx, key: string, noun: string) {
  const seen = new Map<string, number>()
  items.forEach((item, index) => {
    const title = item.title.trim().toLowerCase()
    if (!title) return
    if (seen.has(title)) ctx.addIssue({ code: 'custom', path: [key, index, 'title'], message: `Use a different title for each ${noun}.` })
    else seen.set(title, index)
  })
}

const start = z
  .object({
    trigger: z.enum(['keyword', 'first_inbound', 'new_contact', 'manual']),
    keywords: z.array(z.string()).max(MAX_KEYWORDS, `Use ${MAX_KEYWORDS} keywords or fewer.`),
    keyword_match: z.enum(['exact', 'contains']),
  })
  .superRefine((value, ctx) => {
    if (value.trigger === 'keyword' && value.keywords.length === 0) {
      ctx.addIssue({ code: 'custom', path: ['keywords'], message: 'Add at least one keyword.' })
    }
  })

const sendMessage = z
  .object({
    text: optionalText(4096),
    media_id: z.string().nullable(),
    media_type: z.enum(MEDIA_KINDS).nullable(),
    media_name: optionalText(255).optional(),
  })
  .superRefine((value, ctx) => {
    if (!value.media_id && !value.text.trim()) ctx.addIssue({ code: 'custom', path: ['text'], message: 'Enter the message, or attach a file.' })
    if (value.media_id && value.text.trim().length > MAX_CAPTION) {
      ctx.addIssue({ code: 'custom', path: ['text'], message: `With a file, the text is its caption: at most ${MAX_CAPTION} characters.` })
    }
  })

const sendButtons = z
  .object({
    text: text(1024, 'Enter the message text.'),
    header: optionalText(60),
    footer: optionalText(60),
    buttons: z
      .array(z.object({ id: optionId, title: text(20, 'Enter the button text.') }))
      .min(1, 'Add at least one button.')
      .max(3, 'WhatsApp allows up to 3 buttons.'),
    no_reply_minutes: timer('the wait'),
  })
  .superRefine((value, ctx) => uniqueTitles(value.buttons, ctx, 'buttons', 'button'))

const sendList = z
  .object({
    text: text(1024, 'Enter the message text.'),
    header: optionalText(60),
    footer: optionalText(60),
    button_label: text(20, 'Enter the text of the menu button.'),
    rows: z
      .array(z.object({ id: optionId, title: text(24, 'Enter the option title.'), description: optionalText(72) }))
      .min(1, 'Add at least one option.')
      .max(10, 'WhatsApp lists allow up to 10 options.'),
    no_reply_minutes: timer('the wait'),
  })
  .superRefine((value, ctx) => uniqueTitles(value.rows, ctx, 'rows', 'option'))

const askQuestion = z
  .object({
    text: text(1024, 'Enter the question.'),
    save_to: z.object({ kind: z.enum(['variable', 'contact_name', 'contact_email', 'attribute']), key: z.string().optional() }),
    answer_type: z.enum(['text', 'number', 'email', 'phone', 'date']),
    retries: z.number({ error: 'Enter how many retries.' }).int('Use a whole number.').min(0, 'Use 0 to 5.').max(5, 'Use 0 to 5.'),
    retry_text: optionalText(1024),
    timeout_minutes: timer('the timeout'),
  })
  .superRefine((value, ctx) => {
    const key = value.save_to.key?.trim() ?? ''
    if (value.save_to.kind === 'variable' && !VARIABLE_NAME_PATTERN.test(key)) {
      ctx.addIssue({
        code: 'custom',
        path: ['save_to', 'key'],
        message: key ? 'Start with a lowercase letter; use lowercase letters, digits and _.' : 'Name the variable, for example city.',
      })
    }
    if (value.save_to.kind === 'attribute') {
      if (!key) ctx.addIssue({ code: 'custom', path: ['save_to', 'key'], message: 'Enter the attribute key, for example city.' })
      else if (key.length > 64) ctx.addIssue({ code: 'custom', path: ['save_to', 'key'], message: 'Use 64 characters or fewer.' })
    }
  })

const conditionTests = ['reply_contains', 'variable_equals', 'variable_contains', 'variable_empty', 'has_tag', 'business_hours'] as const
const condition = z
  .object({
    test: z.enum(conditionTests),
    values: z.array(z.string()).optional(),
    variable: z.string().optional(),
    value: z.string().optional(),
    tag_id: z.string().optional(),
  })
  .superRefine((value, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message })
    if (value.test === 'reply_contains') {
      const words = value.values ?? []
      if (!words.length) issue('values', 'Add at least one word.')
      else if (words.length > 20) issue('values', 'Use 20 words or fewer.')
    }
    if (value.test.startsWith('variable_')) {
      if (!value.variable?.trim()) issue('variable', 'Choose or type a variable.')
      if (value.test !== 'variable_empty' && (value.value ?? '').length > 256) issue('value', 'Use 256 characters or fewer.')
    }
    if (value.test === 'has_tag' && !value.tag_id) issue('tag_id', 'Choose a tag.')
  })

const tags = z.object({ tag_ids: z.array(z.string()).min(1, 'Choose at least one tag.').max(50, 'Use 50 tags or fewer.') })

const setContactField = z
  .object({ field: z.enum(['name', 'email', 'attribute']), key: z.string().optional(), value: optionalText(1024) })
  .superRefine((value, ctx) => {
    if (value.field !== 'attribute') return
    const key = value.key?.trim() ?? ''
    if (!key) ctx.addIssue({ code: 'custom', path: ['key'], message: 'Enter the attribute key, for example city.' })
    else if (key.length > 64) ctx.addIssue({ code: 'custom', path: ['key'], message: 'Use 64 characters or fewer.' })
  })

const optIn = z
  .object({
    text: text(1024, 'Enter the question to ask.'),
    yes_label: text(20, 'Enter the button text.'),
    no_label: text(20, 'Enter the button text.'),
    confirmation_text: optionalText(4096),
    decline_text: optionalText(4096),
    no_reply_minutes: timer('the wait'),
  })
  .superRefine((value, ctx) => {
    if (value.yes_label.trim() && value.yes_label.trim().toLowerCase() === value.no_label.trim().toLowerCase()) {
      ctx.addIssue({ code: 'custom', path: ['no_label'], message: 'Use different text for the two buttons.' })
    }
  })

const wait = z
  .object({
    amount: z.number({ error: 'Enter how long to wait.' }).int('Use a whole number.').min(1, 'Wait at least 1.').max(MAX_TIMER_MINUTES, `Use at most ${fmt(MAX_TIMER_MINUTES)}.`),
    unit: z.enum(['minutes', 'hours', 'days']),
  })
  .superRefine((value, ctx) => {
    if (waitMinutes(value) > MAX_WAIT_MINUTES) ctx.addIssue({ code: 'custom', path: ['amount'], message: 'Wait at most 30 days in total.' })
  })

export const configSchemas: Record<FlowNodeType, z.ZodType<NodeConfig>> = {
  start,
  send_message: sendMessage,
  send_buttons: sendButtons,
  send_list: sendList,
  ask_question: askQuestion,
  condition,
  add_tags: tags,
  remove_tags: tags,
  set_contact_field: setContactField,
  assign: z.object({ user_id: z.string().min(1, 'Choose a team member.') }),
  handover: z.object({ text: optionalText(4096), user_id: z.string().nullable() }),
  opt_in_request: optIn,
  send_template: z.object({
    template_id: z.string().min(1, 'Choose an approved template.'),
    body_params: z.array(variableSourceSchema),
    // The uploaded file for a picture, video or document header (inbox media id).
    header_media_id: z.string().optional(),
    // The offer code for a template with a copy-code button: one fixed code for everyone.
    coupon_code: z
      .string()
      .optional()
      .superRefine((value, ctx) => {
        const problem = value?.trim() ? offerCodeError(value.trim()) : null
        if (problem) ctx.addIssue({ code: 'custom', message: problem })
      }),
  }),
  send_store: z
    .object({ kind: z.enum(['shop_menu', 'catalog', 'collection']), collection_id: z.string().optional() })
    .superRefine((value, ctx) => {
      if (value.kind === 'collection' && !value.collection_id) ctx.addIssue({ code: 'custom', path: ['collection_id'], message: 'Choose a collection.' })
    }),
  wait,
  go_to_flow: z.object({ flow_id: z.string().min(1, 'Choose a flow.') }),
  end: z.object({}),
}

const unitMinutes = { minutes: 1, hours: 60, days: 1440 } as const

export function waitMinutes(config: { amount?: unknown; unit?: unknown }): number {
  const amount = typeof config.amount === 'number' ? config.amount : 0
  const unit = typeof config.unit === 'string' && config.unit in unitMinutes ? (config.unit as keyof typeof unitMinutes) : 'minutes'
  return amount * unitMinutes[unit]
}

const str = (value: unknown) => (typeof value === 'string' ? value : '')
const nullableNumber = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null)
const nullableString = (value: unknown) => (typeof value === 'string' && value ? value : null)

/** The stored config with every field the form needs, using the type's defaults for missing ones. */
export function withDefaults(type: FlowNodeType, config: NodeConfig | null | undefined): NodeConfig {
  const merged: NodeConfig = { ...defaultConfig(type), ...(config ?? {}) }
  if (type === 'ask_question') {
    const saveTo = (typeof merged.save_to === 'object' && merged.save_to ? merged.save_to : {}) as { kind?: unknown; key?: unknown }
    merged.save_to = { kind: str(saveTo.kind) || 'variable', key: str(saveTo.key) }
  }
  if (type === 'condition') {
    merged.values = Array.isArray(merged.values) ? merged.values : []
    merged.variable = str(merged.variable)
    merged.value = str(merged.value)
    merged.tag_id = str(merged.tag_id)
  }
  if (type === 'set_contact_field') merged.key = str(merged.key)
  if (type === 'send_message') {
    merged.media_id = nullableString(merged.media_id)
    merged.media_type = nullableString(merged.media_type)
    merged.media_name = str(merged.media_name)
  }
  if (type === 'send_store') merged.collection_id = str(merged.collection_id)
  if (type === 'handover') merged.user_id = str(merged.user_id)
  return merged
}

/** The config to store from form values: only the fields the chosen options use. */
export function normalizeConfig(type: FlowNodeType, values: NodeConfig): NodeConfig {
  switch (type) {
    case 'start': {
      const trigger = str(values.trigger) || 'manual'
      return { trigger, keywords: trigger === 'keyword' && Array.isArray(values.keywords) ? values.keywords : [], keyword_match: str(values.keyword_match) || 'exact' }
    }
    case 'send_message': {
      const mediaId = nullableString(values.media_id)
      return {
        text: str(values.text),
        media_id: mediaId,
        media_type: mediaId ? nullableString(values.media_type) : null,
        media_name: mediaId ? str(values.media_name) : '',
      }
    }
    case 'send_buttons':
    case 'send_list':
    case 'opt_in_request':
      return { ...values, no_reply_minutes: nullableNumber(values.no_reply_minutes) }
    case 'ask_question': {
      const saveTo = (values.save_to ?? {}) as { kind?: unknown; key?: unknown }
      const kind = str(saveTo.kind) || 'variable'
      return {
        ...values,
        save_to: kind === 'variable' || kind === 'attribute' ? { kind, key: str(saveTo.key).trim() } : { kind },
        timeout_minutes: nullableNumber(values.timeout_minutes),
      }
    }
    case 'condition': {
      const test = str(values.test) || 'reply_contains'
      if (test === 'reply_contains') return { test, values: Array.isArray(values.values) ? values.values : [] }
      if (test === 'variable_equals' || test === 'variable_contains') return { test, variable: str(values.variable).trim(), value: str(values.value) }
      if (test === 'variable_empty') return { test, variable: str(values.variable).trim() }
      if (test === 'has_tag') return { test, tag_id: str(values.tag_id) }
      return { test }
    }
    case 'set_contact_field': {
      const field = str(values.field) || 'name'
      return field === 'attribute' ? { field, key: str(values.key).trim(), value: str(values.value) } : { field, value: str(values.value) }
    }
    case 'handover':
      return { text: str(values.text), user_id: nullableString(values.user_id) }
    case 'send_store': {
      const kind = str(values.kind) || 'shop_menu'
      return kind === 'collection' ? { kind, collection_id: str(values.collection_id) } : { kind }
    }
    default:
      return values
  }
}

/** Problems with a node's config as `{field, message}`, empty when it is valid. */
export function configIssues(type: FlowNodeType, config: NodeConfig | null | undefined): { field: string; message: string }[] {
  const result = configSchemas[type].safeParse(withDefaults(type, config))
  if (result.success) return []
  return result.error.issues.map((issue) => ({ field: issue.path.join('.'), message: issue.message }))
}
