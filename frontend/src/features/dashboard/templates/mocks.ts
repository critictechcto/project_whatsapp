import { HttpResponse } from 'msw'
import type { Schemas } from '../../../api/types'
import { db, type Mutable } from '../../../mocks/db'
import { daysAgo, ids, seedTemplateSample, seedTemplates } from '../../../mocks/seed'
import { authorize, errorResponse, http, mockDelay, notFound, nowIso, paginate, uuid, validationError } from '../../../mocks/utils'
import { inboxState } from '../inbox/mockData'
import type { AreaMockHandlers } from '../registry/types'
import { isSampleFormat, type SampleFormat } from './lib/sample'
import { validateTemplate } from './lib/validate'

type MockTemplate = Mutable<Schemas['MessageTemplate']> & {
  /** When a PENDING template flips to APPROVED (ms epoch), checked on the next fetch. */
  reviewAt?: number
}

/** Tunable from tests. Review is slow enough in tests that a submitted template stays pending. */
export const templateMockConfig = {
  reviewDelayMs: import.meta.env.MODE === 'test' ? 60_000 : 8_000,
  /** How long a sample upload takes in mock mode. */
  sampleUploadDelayMs: 1_200,
}

const MB = 1024 * 1024
const sampleLimits: Record<SampleFormat, { types: string[]; maxBytes: number }> = {
  IMAGE: { types: ['image/jpeg', 'image/png'], maxBytes: 5 * MB },
  VIDEO: { types: ['video/mp4'], maxBytes: 16 * MB },
  DOCUMENT: { types: ['application/pdf'], maxBytes: 16 * MB },
}

const MP4_BRANDS = ['isom', 'iso2', 'iso4', 'iso5', 'iso6', 'mp41', 'mp42', 'avc1', 'M4V ', 'dash']

/** The type from the file's first bytes, as the backend reads it. */
async function sniffSample(file: Blob): Promise<string | null> {
  const head = new Uint8Array(await file.slice(0, 16).arrayBuffer())
  const starts = (...bytes: number[]) => bytes.every((byte, i) => head[i] === byte)
  if (starts(0xff, 0xd8, 0xff)) return 'image/jpeg'
  if (starts(0x89, 0x50, 0x4e, 0x47)) return 'image/png'
  if (starts(0x25, 0x50, 0x44, 0x46)) return 'application/pdf'
  const ftyp = String.fromCharCode(...head.slice(4, 8))
  const brand = String.fromCharCode(...head.slice(8, 12))
  if (ftyp === 'ftyp' && MP4_BRANDS.includes(brand)) return 'video/mp4'
  return null
}

function sampleWord(format: SampleFormat) {
  return format === 'DOCUMENT' ? 'PDF' : format.toLowerCase()
}

type Seed = Pick<MessageTemplate, 'id' | 'name' | 'language' | 'category' | 'status' | 'components'> & {
  quality?: Schemas['TemplateQualityScoreEnum']
  rejected_reason?: string
  age: number
}
type MessageTemplate = Schemas['MessageTemplate']

const templateId = (suffix: string) => `a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d${suffix}`

/** Extra demo templates on top of the shared seeds (which keep their ids for other areas). */
const extraSeeds: Seed[] = [
  {
    id: templateId('55'),
    name: 'order_shipped',
    language: 'hi',
    category: 'UTILITY',
    status: 'APPROVED',
    quality: 'GREEN',
    age: 20,
    components: [
      { type: 'HEADER', format: 'TEXT', text: 'ऑर्डर {{1}} भेज दिया गया है', example: { header_text: ['SS-10482'] } },
      {
        type: 'BODY',
        text: 'नमस्ते {{1}}, आपका ऑर्डर *{{2}}* भेज दिया गया है और {{3}} तक पहुँच जाएगा।',
        example: { body_text: [['अनन्या', '1 किलो काजू कतली', '14 सितंबर']] },
      },
      { type: 'FOOTER', text: 'शर्मा स्वीट्स, जयपुर' },
      {
        type: 'BUTTONS',
        buttons: [
          { type: 'URL', text: 'ऑर्डर ट्रैक करें', url: 'https://sharmasweets.in/track/{{1}}', example: ['https://sharmasweets.in/track/SS-10482'] },
        ],
      },
    ],
  },
  {
    id: templateId('56'),
    name: 'diwali_offer_2026',
    language: 'en',
    category: 'MARKETING',
    status: 'APPROVED',
    quality: 'YELLOW',
    age: 12,
    components: [
      { type: 'HEADER', format: 'IMAGE', example: { header_handle: ['4::aW1hZ2UvanBlZw==:ARbDiwaliHamper2026'] } },
      {
        type: 'BODY',
        text: 'Happy Diwali, {{1}}! Get *{{2}} off* on sweet boxes and dry-fruit hampers till {{3}}. Use the code below at checkout.',
        example: { body_text: [['Kabir', '20%', '2 Nov']] },
      },
      { type: 'FOOTER', text: 'Reply STOP to opt out' },
      {
        type: 'BUTTONS',
        buttons: [
          { type: 'COPY_CODE', example: 'DIWALI26' },
          { type: 'URL', text: 'Shop hampers', url: 'https://sharmasweets.in/diwali' },
          { type: 'QUICK_REPLY', text: 'Stop promotions' },
        ],
      },
    ],
  },
  {
    id: templateId('57'),
    name: 'otp_login',
    language: 'en',
    category: 'AUTHENTICATION',
    status: 'APPROVED',
    quality: 'GREEN',
    age: 18,
    components: [
      { type: 'BODY', add_security_recommendation: true },
      { type: 'FOOTER', code_expiration_minutes: 10 },
      { type: 'BUTTONS', buttons: [{ type: 'OTP', otp_type: 'COPY_CODE', text: 'Copy code' }] },
    ],
  },
  {
    id: templateId('58'),
    name: 'cod_confirmation',
    language: 'en',
    category: 'UTILITY',
    status: 'PAUSED',
    quality: 'RED',
    age: 50,
    components: [
      {
        type: 'BODY',
        text: 'Hi {{1}}, please confirm your cash-on-delivery order {{2}} of ₹{{3}} before we pack it.',
        example: { body_text: [['Meera', 'SS-10377', '1,480']] },
      },
      { type: 'BUTTONS', buttons: [{ type: 'QUICK_REPLY', text: 'Yes, confirm' }, { type: 'QUICK_REPLY', text: 'Cancel order' }] },
    ],
  },
  {
    id: templateId('59'),
    name: 'wholesale_price_list',
    language: 'en',
    category: 'MARKETING',
    status: 'DISABLED',
    quality: 'RED',
    age: 70,
    components: [
      { type: 'HEADER', format: 'DOCUMENT', example: { header_handle: ['4::YXBwbGljYXRpb24vcGRm:ARbPriceList'] } },
      {
        type: 'BODY',
        text: 'Namaste {{1}}, our wholesale price list for {{2}} is attached. Call us to place a bulk order.',
        example: { body_text: [['Suresh', 'September']] },
      },
      { type: 'BUTTONS', buttons: [{ type: 'PHONE_NUMBER', text: 'Call Sharma Sweets', phone_number: '+919829011223' }] },
    ],
  },
  {
    id: templateId('5a'),
    name: 'delivery_slot_offer',
    language: 'en',
    category: 'UTILITY',
    status: 'REJECTED',
    rejected_reason: 'INCORRECT_CATEGORY',
    age: 6,
    components: [
      {
        type: 'BODY',
        text: 'Hi {{1}}, your delivery slot is {{2}}. Add a box of motichoor laddoos for just ₹199 today!',
        example: { body_text: [['Tara', '12 Sep, 4-6 PM']] },
      },
    ],
  },
  {
    id: templateId('5b'),
    name: 'rakhi_hamper_launch',
    language: 'en',
    category: 'MARKETING',
    status: 'DRAFT',
    age: 2,
    components: [
      { type: 'HEADER', format: 'TEXT', text: 'Raksha Bandhan hampers are here' },
      {
        type: 'BODY',
        text: 'Hi {{1}}, surprise your sibling with our Rakhi hampers starting at ₹{{2}}. Free delivery in Jaipur.',
        example: { body_text: [['Diya', '499']] },
      },
      { type: 'FOOTER', text: 'Reply STOP to opt out' },
    ],
  },
  {
    // Made in WhatsApp Manager and synced: UpChatz can't send carousels yet.
    id: templateId('5c'),
    name: 'new_arrivals_carousel',
    language: 'en',
    category: 'MARKETING',
    status: 'APPROVED',
    quality: 'GREEN',
    age: 9,
    components: [
      { type: 'BODY', text: 'New this week at Sharma Sweets. Swipe to see them.' },
      {
        type: 'CAROUSEL',
        cards: [
          { components: [{ type: 'HEADER', format: 'IMAGE' }, { type: 'BODY', text: 'Kesar peda' }] },
          { components: [{ type: 'HEADER', format: 'IMAGE' }, { type: 'BODY', text: 'Badam barfi' }] },
        ],
      },
    ],
  },
  {
    // A location header: it opens and shows, but can't be sent from UpChatz.
    id: templateId('5d'),
    name: 'shop_location',
    language: 'en',
    category: 'UTILITY',
    status: 'APPROVED',
    quality: 'GREEN',
    age: 15,
    components: [
      { type: 'HEADER', format: 'LOCATION' },
      { type: 'BODY', text: 'Hi {{1}}, your order is ready to pick up at our shop.', example: { body_text: [['Meera']] } },
    ],
  },
]

function sharedSeeds)(): Seed[] {
  return seedTemplates.map((template, index) => ({
    ...(JSON.parse(JSON.stringify(template)) as Omit<Seed, 'age'>),
    quality: template.status === 'APPROVED' ? 'GREEN' : 'UNKNOWN',
    age: 35 - index,
  }))
}

function build(seed: Seed, index: number): MockTemplate {
  const submitted = seed.status !== 'DRAFT'
  return {
    id: seed.id,
    waba: ids.waba,
    meta_template_id: submitted ? `8812${index}4455667788` : '',
    name: seed.name,
    language: seed.language,
    category: seed.category,
    previous_category: seed.id === templateId('5a') ? 'MARKETING' : seed.category,
    status: seed.status,
    rejected_reason: seed.rejected_reason ?? '',
    quality_score: seed.quality ?? 'UNKNOWN',
    components: JSON.parse(JSON.stringify(seed.components)) as MessageTemplate['components'],
    sample_media: seedTemplateSample(seed.id),
    submitted_at: submitted ? daysAgo(seed.age - 0.2) : null,
    last_synced_at: submitted ? daysAgo(1) : null,
    created_by: ids.demoUser,
    created_at: daysAgo(seed.age),
    updated_at: daysAgo(Math.min(seed.age, 1)),
  }
}

type TemplateState = Map<string, MockTemplate[]>

/** `resetMockDb` replaces `db.workspaces` with a new array, so keying on it resets this state too. */
const states = new WeakMap<object, TemplateState>()

function state(): TemplateState {
  let current = states.get(db.workspaces)
  if (!current) {
    current = new Map([[ids.sharmaSweets, [...sharedSeeds(), ...extraSeeds].map(build)]])
    states.set(db.workspaces, current)
  }
  return current
}

function templatesOf(workspaceId: string): MockTemplate[] {
  const all = state()
  if (!all.has(workspaceId)) all.set(workspaceId, [])
  return all.get(workspaceId)!
}

/** A workspace's mock template by id, for other areas' mocks (the store checks mapped templates). */
export function mockTemplate(workspaceId: string, id: string): Schemas['MessageTemplate'] | undefined {
  return templatesOf(workspaceId).find((template) => template.id === id)
}

/** Seeded WABAs: only Sharma Sweets is connected (matches the shared WhatsApp fallbacks). */
function wabaIds(workspaceId: string): string[] {
  return workspaceId === ids.sharmaSweets ? [ids.waba] : []
}

function resolveReviews(templates: MockTemplate[]) {
  const now = Date.now()
  for (const template of templates) {
    if (template.status === 'PENDING' && template.reviewAt !== undefined && template.reviewAt <= now) {
      template.status = 'APPROVED'
      template.quality_score = 'UNKNOWN'
      template.last_synced_at = nowIso()
      template.updated_at = nowIso()
      delete template.reviewAt
    }
  }
}

function serialize(template: MockTemplate): MessageTemplate {
  const { reviewAt: _reviewAt, ...rest } = template
  return rest
}

const editable = (template: MockTemplate) => template.status === 'DRAFT' || template.status === 'REJECTED'

const duplicateNameError = () =>
  validationError({ name: ['A template with this name and language already exists for this account.'] })

type WriteBody = Partial<Record<'waba' | 'name' | 'language' | 'category' | 'components' | 'sample_media_id', unknown>>

const SAMPLE_TYPES: Record<SampleFormat, string[]> = {
  IMAGE: ['image/jpeg', 'image/png'],
  VIDEO: ['video/mp4'],
  DOCUMENT: ['application/pdf'],
}

function headerFormatOf(components: unknown): string {
  const header = (Array.isArray(components) ? components : []).find(
    (component) => String((component as { type?: unknown })?.type ?? '').toUpperCase() === 'HEADER',
  ) as { format?: unknown } | undefined
  return String(header?.format ?? '').toUpperCase()
}

/**
 * The kept sample a write links, as the backend decides it: only a file of this workspace (else
 * "does not exist") that fits the header; a header without a picture, video or document unlinks it.
 * Returns `undefined` when the body doesn't mention it (the link stays as it was).
 */
function linkSample(workspaceId: string, body: WriteBody, components: unknown): { sample?: MessageTemplate['sample_media']; error?: Response } {
  const format = headerFormatOf(components)
  if (!('sample_media_id' in body)) return {}
  const id = body.sample_media_id
  if (id === null || id === '' || !isSampleFormat(format)) return { sample: null }
  const upload = inboxState().uploads.get(String(id))
  if (!upload || upload.workspaceId !== workspaceId) {
    return { error: validationError({ sample_media_id: [`Invalid pk "${String(id)}" - object does not exist.`] }) }
  }
  if (!SAMPLE_TYPES[format].includes(upload.asset.mime_type)) {
    return { error: validationError({ sample_media_id: ["This file doesn't fit the header's type."] }) }
  }
  const { id: assetId, file_name, mime_type, size } = upload.asset
  return { sample: { id: assetId, file_name, mime_type, size } }
}

/** A linked sample that no longer fits the header is unlinked (never deleted). */
function sampleThatFits(sample: MessageTemplate['sample_media'], components: unknown): MessageTemplate['sample_media'] {
  const format = headerFormatOf(components)
  return sample && isSampleFormat(format) && SAMPLE_TYPES[format].includes(sample.mime_type) ? sample : null
}

export const handlers: AreaMockHandlers = [
  http.get('/api/v1/templates/', ({ request, query, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const templates = templatesOf(ctx.workspace.id)
    resolveReviews(templates)
    const status = query.get('status')
    const category = query.get('category')
    const language = query.get('language')
    const waba = query.get('waba')
    const search = (query.get('search') ?? '').toLowerCase()
    const items = templates
      .filter(
        (t) =>
          (!status || t.status === status) &&
          (!category || t.category === category) &&
          (!language || t.language === language) &&
          (!waba || t.waba === waba) &&
          (!search || t.name.includes(search)),
      )
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map(serialize)
    return response(200).json(paginate(request, items))
  }),

  http.post('/api/v1/templates/', async ({ request, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const body = (await request.json()) as WriteBody
    if (typeof body.waba !== 'string' || !wabaIds(ctx.workspace.id).includes(body.waba)) {
      return response.untyped(validationError({ waba: [`Invalid pk "${String(body.waba ?? '')}" - object does not exist.`] }))
    }
    const errors = validateTemplate(body as Required<WriteBody>)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const templates = templatesOf(ctx.workspace.id)
    if (templates.some((t) => t.waba === body.waba && t.name === body.name && t.language === body.language)) {
      return response.untyped(duplicateNameError())
    }
    const linked = linkSample(ctx.workspace.id, body, body.components)
    if (linked.error) return response.untyped(linked.error)
    const now = nowIso()
    const template: MockTemplate = {
      id: uuid(),
      waba: body.waba,
      meta_template_id: '',
      name: body.name as string,
      language: body.language as string,
      category: body.category as MessageTemplate['category'],
      previous_category: body.category as MessageTemplate['category'],
      status: 'DRAFT',
      rejected_reason: '',
      quality_score: 'UNKNOWN',
      components: body.components as MessageTemplate['components'],
      sample_media: linked.sample ?? null,
      submitted_at: null,
      last_synced_at: null,
      created_by: ctx.user.id,
      created_at: now,
      updated_at: now,
    }
    templates.push(template)
    return response(201).json(serialize(template))
  }),

  http.get('/api/v1/templates/{id}/', ({ request, params, response }) => {
    const ctx = authorize(request)
    if (ctx instanceof Response) return response.untyped(ctx)
    const templates = templatesOf(ctx.workspace.id)
    resolveReviews(templates)
    const template = templates.find((t) => t.id === params.id)
    return template ? response(200).json(serialize(template)) : response.untyped(notFound())
  }),

  http.patch('/api/v1/templates/{id}/', async ({ request, params, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const templates = templatesOf(ctx.workspace.id)
    const template = templates.find((t) => t.id === params.id)
    if (!template) return response.untyped(notFound())
    if (!editable(template)) {
      return response.untyped(errorResponse(409, 'template_not_editable', 'Only draft or rejected templates can be changed.'))
    }
    const body = (await request.json()) as WriteBody
    if (template.meta_template_id) {
      const locked = (['waba', 'name', 'language'] as const).filter((field) => field in body && body[field] !== template[field])
      if (locked.length) {
        return response.untyped(validationError(Object.fromEntries(locked.map((field) => [field, ['Cannot be changed after the template was submitted.']]))))
      }
    }
    const { sample_media_id: _sampleId, ...fields } = body
    const next = { ...template, ...fields } as MockTemplate
    const linked = linkSample(ctx.workspace.id, body, next.components)
    if (linked.error) return response.untyped(linked.error)
    next.sample_media = linked.sample !== undefined ? linked.sample : sampleThatFits(template.sample_media, next.components)
    const errors = validateTemplate(next)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    if (templates.some((t) => t.id !== template.id && t.waba === next.waba && t.name === next.name && t.language === next.language)) {
      return response.untyped(duplicateNameError())
    }
    Object.assign(template, next, { updated_at: nowIso() })
    return response(200).json(serialize(template))
  }),

  http.delete('/api/v1/templates/{id}/', async ({ request, params, response }) => {
    await mockDelay()
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const templates = templatesOf(ctx.workspace.id)
    const index = templates.findIndex((t) => t.id === params.id)
    if (index === -1) return response.untyped(notFound())
    templates.splice(index, 1)
    return response.untyped(new HttpResponse(null, { status: 204 }))
  }),

  http.post('/api/v1/templates/{id}/submit/', async ({ request, params, response }) => {
    await mockDelay(500)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const template = templatesOf(ctx.workspace.id).find((t) => t.id === params.id)
    if (!template) return response.untyped(notFound())
    if (!editable(template)) {
      return response.untyped(errorResponse(409, 'template_not_submittable', 'Only draft or rejected templates can be submitted.'))
    }
    const errors = validateTemplate(template)
    if (Object.keys(errors).length) return response.untyped(validationError(errors))
    const header = template.components.find((component) => String(component.type).toUpperCase() === 'HEADER') as
      | { format?: string; example?: { header_handle?: unknown } }
      | undefined
    const headerFormat = String(header?.format ?? '').toUpperCase()
    const handles = header?.example?.header_handle
    if (isSampleFormat(headerFormat) && !(Array.isArray(handles) && typeof handles[0] === 'string' && handles[0].trim())) {
      return response.untyped(
        errorResponse(400, 'header_sample_required', `Add a sample ${sampleWord(headerFormat)} for the header before submitting. Meta looks at it when it reviews the template.`),
      )
    }
    const now = nowIso()
    Object.assign(template, {
      meta_template_id: template.meta_template_id || String(Date.now()),
      status: 'PENDING',
      rejected_reason: '',
      submitted_at: now,
      updated_at: now,
      reviewAt: Date.now() + templateMockConfig.reviewDelayMs,
    })
    return response(200).json(serialize(template))
  }),

  // Mock-only: a file named with "slow" uploads for 30 s, "refuse" is refused by "Meta" and
  // "disconnected" fails as if the number were not connected (for demos and screenshots).
  http.post('/api/v1/templates/media-samples/', async ({ request, response }) => {
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const form = await request.formData()
    const file = form.get('file')
    const format = String(form.get('header_format') ?? '')
    const waba = String(form.get('waba') ?? '')
    if (!(file instanceof Blob)) return response.untyped(validationError({ file: ['No file was submitted.'] }))
    if (!isSampleFormat(format)) return response.untyped(validationError({ header_format: ['Choose IMAGE, VIDEO or DOCUMENT.'] }))
    if (!wabaIds(ctx.workspace.id).includes(waba)) return response.untyped(validationError({ waba: ['Invalid pk - object does not exist.'] }))
    const name = file instanceof File ? file.name.toLowerCase() : ''
    await mockDelay(name.includes('slow') ? 30_000 : templateMockConfig.sampleUploadDelayMs)
    const limits = sampleLimits[format]
    const type = await sniffSample(file)
    if (!type || !limits.types.includes(type)) {
      const hint = { IMAGE: 'a JPG or PNG picture', VIDEO: 'an MP4 video', DOCUMENT: 'a PDF' }[format]
      return response.untyped(errorResponse(400, 'unsupported_file_type', `This file can't be used for a ${sampleWord(format)} header. Choose ${hint}.`))
    }
    if (file.size > limits.maxBytes) {
      return response.untyped(
        errorResponse(413, 'file_too_large', `This file is too big. A sample ${sampleWord(format)} can be up to ${limits.maxBytes / MB} MB.`),
      )
    }
    if (name.includes('disconnected')) {
      return response.untyped(errorResponse(409, 'whatsapp_not_connected', 'WhatsApp needs to be reconnected before you can add a sample.'))
    }
    if (name.includes('refuse')) {
      return response.untyped(errorResponse(400, 'sample_upload_failed', 'Meta did not accept this file: The file could not be processed.'))
    }
    // Like the backend, a private copy is kept as a workspace file (the inbox media) to reuse when sending.
    const fileName = file instanceof File ? file.name : 'sample'
    const asset = { id: uuid(), mime_type: type, file_name: fileName, size: file.size, created_at: nowIso() }
    inboxState().uploads.set(asset.id, { asset, blob: file, workspaceId: ctx.workspace.id })
    return response(201).json({
      header_handle: `4::mock:${uuid()}`,
      header_format: format,
      mime_type: type,
      size: file.size,
      media_id: asset.id,
      file_name: fileName,
    })
  }),

  http.post('/api/v1/templates/sync/', async ({ request, response }) => {
    await mockDelay(600)
    const ctx = authorize(request, 'admin')
    if (ctx instanceof Response) return response.untyped(ctx)
    const templates = templatesOf(ctx.workspace.id)
    resolveReviews(templates)
    const now = nowIso()
    for (const template of templates) if (template.meta_template_id) template.last_synced_at = now
    return response(202).json({ queued: wabaIds(ctx.workspace.id) })
  }),
]
