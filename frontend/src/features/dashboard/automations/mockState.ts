/**
 * In-memory automation data for mock mode and tests, rebuilt whenever the shared mock database
 * is reset (before each test).
 */
import type { Schemas } from '../../../api/types'
import { db, type Mutable } from '../../../mocks/db'
import { ids, indianMobile, indianName, seedMediaFiles, seedTags, seedTemplates } from '../../../mocks/seed'

export type MockRule = Mutable<Schemas['AutomationRule']>
export type RuleRecord = { workspaceId: string; rule: MockRule }
export type RunRecord = { workspaceId: string; run: Schemas['AutomationRun'] }
export type MockBusinessHours = { enabled: boolean; schedule: Schemas['BusinessHoursSlot'][] }
export type MockFlowGraph = Schemas['FlowGraph']
export type MockFlow = Mutable<Omit<Schemas['Flow'], 'draft_graph'>> & { draft_graph: MockFlowGraph }
export type MockFlowVersion = { version: Schemas['FlowVersion']; graph: MockFlowGraph }
export type FlowRecord = { workspaceId: string; flow: MockFlow; versions: MockFlowVersion[] }
export type MockFlowSession = Mutable<Omit<Schemas['FlowSessionDetail'], 'steps'>> & { steps: Schemas['FlowStep'][] }
export type FlowSessionRecord = { workspaceId: string; session: MockFlowSession }

export const flowIds = {
  leadCapture: 'f1a00000-0000-4000-8000-000000000001',
  giftBox: 'f1a00000-0000-4000-8000-000000000002',
} as const

const pad12 = (n: number) => String(n).padStart(12, '0')
/** Same contact ids, names and numbers as the contacts and inbox seeds. */
export const flowContact = (i: number): Schemas['FlowSessionContact'] => ({
  id: `e0f1a2b3-c4d5-4e6f-8a9b-${pad12(i + 1)}`,
  name: indianName(i),
  phone_e164: indianMobile(i),
})
/** Seeded inbox conversation of each seeded contact index (`inbox/mockData.ts`). */
const conversationByContact: Record<number, number> = { 1: 1, 2: 2, 5: 3, 4: 4, 7: 5, 8: 6, 10: 7, 11: 8, 12: 9, 6: 10 }
const conversationIdFor = (n: number) => `c3d4e5f6-a7b8-4c9d-8e0f-${pad12(n)}`

/** The latest conversation of a seeded contact, or null when it has none. */
export function flowConversationFor(contactId: string): string | null {
  const match = /^e0f1a2b3-c4d5-4e6f-8a9b-(\d{12})$/.exec(contactId)
  if (!match) return null
  const n = conversationByContact[Number(match[1]) - 1]
  return n ? conversationIdFor(n) : null
}

export const LIVE_FLOW_SESSION: readonly string[] = ['active', 'waiting_reply', 'waiting_timer']

/** The start graph a new flow gets when the body has none. */
export function defaultFlowGraph(): MockFlowGraph {
  return {
    nodes: [{ id: 'start', type: 'start', position: { x: 0, y: 0 }, config: { trigger: 'manual', keywords: [], keyword_match: 'exact' } }],
    edges: [],
  }
}

function leadCaptureGraph(): MockFlowGraph {
  const node = (id: string, type: Schemas['FlowNodeTypeEnum'], x: number, y: number, config: Record<string, unknown>): Schemas['FlowNode'] => ({
    id,
    type,
    position: { x, y },
    config,
  })
  return {
    nodes: [
      node('start', 'start', 0, 0, { trigger: 'keyword', keywords: ['lead'], keyword_match: 'exact' }),
      node('ask_name', 'ask_question', 360, 0, {
        text: 'Namaste! 🙏 Thanks for writing to Sharma Sweets. What is your name?',
        save_to: { kind: 'contact_name' },
        answer_type: 'text',
        retries: 2,
        retry_text: '',
        timeout_minutes: null,
      }),
      node('ask_city', 'ask_question', 720, 0, {
        text: 'Nice to meet you, {{contact.name}}! Which city are you in?',
        save_to: { kind: 'attribute', key: 'city' },
        answer_type: 'text',
        retries: 2,
        retry_text: '',
        timeout_minutes: null,
      }),
      node('interest', 'send_buttons', 1080, -32, {
        text: 'What would you like to know about?',
        header: '',
        footer: 'Tap a button',
        buttons: [
          { id: 'products', title: 'Products' },
          { id: 'pricing', title: 'Pricing' },
          { id: 'talk', title: 'Talk to us' },
        ],
        no_reply_minutes: null,
      }),
      node('products_info', 'send_message', 1440, -176, {
        text: 'We make kaju katli, motichoor laddoo, ghewar and gift boxes fresh every morning in Jaipur.',
        media_id: null,
        media_type: null,
        media_name: '',
      }),
      node('pricing_info', 'send_message', 1440, 32, {
        text: 'Kaju katli is ₹1,200/kg and motichoor laddoo ₹640/kg. Gift boxes start at ₹450.',
        media_id: null,
        media_type: null,
        media_name: '',
      }),
      node('assign_team', 'assign', 1800, 0, { user_id: ids.priya }),
      node('thanks', 'send_message', 2160, 0, {
        text: 'Thanks {{contact.name}}! Priya from our team will reply here shortly.',
        media_id: null,
        media_type: null,
        media_name: '',
      }),
      node('end', 'end', 2520, 0, {}),
    ],
    edges: [
      { id: 'e_start', source: 'start', source_handle: 'next', target: 'ask_name' },
      { id: 'e_name', source: 'ask_name', source_handle: 'answered', target: 'ask_city' },
      { id: 'e_city', source: 'ask_city', source_handle: 'answered', target: 'interest' },
      { id: 'e_products', source: 'interest', source_handle: 'button:products', target: 'products_info' },
      { id: 'e_pricing', source: 'interest', source_handle: 'button:pricing', target: 'pricing_info' },
      { id: 'e_talk', source: 'interest', source_handle: 'button:talk', target: 'assign_team' },
      { id: 'e_products_assign', source: 'products_info', source_handle: 'next', target: 'assign_team' },
      { id: 'e_pricing_assign', source: 'pricing_info', source_handle: 'next', target: 'assign_team' },
      { id: 'e_assign', source: 'assign_team', source_handle: 'next', target: 'thanks' },
      { id: 'e_thanks', source: 'thanks', source_handle: 'next', target: 'end' },
    ],
  }
}

/** Version 1 of Lead capture: no city question yet. */
function leadCaptureV1(): MockFlowGraph {
  const graph = leadCaptureGraph()
  return {
    nodes: graph.nodes.filter((node) => node.id !== 'ask_city'),
    edges: graph.edges
      .filter((edge) => edge.id !== 'e_city')
      .map((edge) => (edge.id === 'e_name' ? { ...edge, target: 'interest' } : edge)),
  }
}

/** A draft with a template step (a header picture), a video and a document, as saved files. */
function giftBoxGraph(): MockFlowGraph {
  return {
    nodes: [
      { id: 'start', type: 'start', position: { x: 0, y: 0 }, config: { trigger: 'keyword', keywords: ['gift box', 'diwali'], keyword_match: 'contains' } },
      {
        id: 'unboxing',
        type: 'send_message',
        position: { x: 360, y: 0 },
        config: {
          text: 'This year’s Diwali gift box, packed fresh in Jaipur.',
          media_id: seedMediaFiles.video.id,
          media_type: 'video',
          media_name: seedMediaFiles.video.file_name,
        },
      },
      {
        id: 'box_size',
        type: 'send_list',
        position: { x: 720, y: 0 },
        config: {
          text: 'Our Diwali gift boxes come in three sizes. Which one suits you?',
          header: 'Diwali gift boxes',
          footer: '',
          button_label: 'Choose a size',
          rows: [
            { id: 'small', title: 'Small (500 g)', description: '₹450, 4 sweets' },
            { id: 'medium', title: 'Medium (1 kg)', description: '₹850, 8 sweets' },
            { id: 'large', title: 'Large (2 kg)', description: '₹1,600, 12 sweets' },
          ],
          no_reply_minutes: null,
        },
      },
      {
        id: 'price_list',
        type: 'send_message',
        position: { x: 1080, y: -160 },
        config: { text: 'Here is our full Diwali price list.', media_id: seedMediaFiles.document.id, media_type: 'document', media_name: seedMediaFiles.document.file_name },
      },
      {
        id: 'early_access',
        type: 'send_template',
        position: { x: 1080, y: 160 },
        config: {
          template_id: seedTemplates[1].id,
          header_media_id: seedMediaFiles.picture.id,
          body_params: [
            { source: 'contact_field', value: 'name', fallback: 'there' },
            { source: 'static', value: '20 Oct', fallback: '' },
          ],
        },
      },
      { id: 'end', type: 'end', position: { x: 1440, y: 0 }, config: {} },
    ],
    edges: [
      { id: 'e_start', source: 'start', source_handle: 'next', target: 'unboxing' },
      { id: 'e_unboxing', source: 'unboxing', source_handle: 'next', target: 'box_size' },
      { id: 'e_small', source: 'box_size', source_handle: 'row:small', target: 'price_list' },
      { id: 'e_large', source: 'box_size', source_handle: 'row:large', target: 'early_access' },
      { id: 'e_price_list', source: 'price_list', source_handle: 'next', target: 'end' },
      { id: 'e_early_access', source: 'early_access', source_handle: 'next', target: 'end' },
    ],
  }
}

type StepSpec = [nodeId: string, status: Schemas['FlowStepStatusEnum'], detail: string]

function buildFlows(hoursAgo: (hours: number) => string) {
  const graph = leadCaptureGraph()
  const versions: MockFlowVersion[] = [
    {
      version: { id: 'f1a70000-0000-4000-8000-000000000001', number: 1, published_at: hoursAgo(24 * 21), published_by: { id: ids.demoUser, full_name: 'Rohan Sharma', email: 'demo@upchatz.com' } },
      graph: leadCaptureV1(),
    },
    {
      version: { id: 'f1a70000-0000-4000-8000-000000000002', number: 2, published_at: hoursAgo(24 * 9), published_by: { id: ids.priya, full_name: 'Priya Nair', email: 'priya.nair@sharmasweets.in' } },
      graph: leadCaptureGraph(),
    },
  ]
  const flows: FlowRecord[] = [
    {
      workspaceId: ids.sharmaSweets,
      versions,
      flow: {
        id: flowIds.leadCapture,
        name: 'Lead capture',
        status: 'active',
        phone_number_id: null,
        draft_graph: graph,
        priority: 0,
        session_timeout_minutes: 1440,
        published_version: { id: versions[1].version.id, number: 2, published_at: versions[1].version.published_at },
        has_unpublished_changes: false,
        trigger: 'keyword',
        keywords: ['lead'],
        keyword_match: 'exact',
        run_count: 46,
        live_sessions: 0,
        last_triggered_at: hoursAgo(0.4),
        created_at: hoursAgo(24 * 22),
        updated_at: hoursAgo(24 * 9),
      },
    },
    {
      workspaceId: ids.sharmaSweets,
      versions: [],
      flow: {
        id: flowIds.giftBox,
        name: 'Diwali gift box enquiry',
        status: 'draft',
        phone_number_id: null,
        draft_graph: giftBoxGraph(),
        priority: 1,
        session_timeout_minutes: 1440,
        published_version: null,
        has_unpublished_changes: true,
        trigger: null,
        keywords: [],
        keyword_match: 'exact',
        run_count: 0,
        live_sessions: 0,
        last_triggered_at: null,
        created_at: hoursAgo(30),
        updated_at: hoursAgo(3),
      },
    },
  ]

  const types = new Map(graph.nodes.map((node) => [node.id, node.type]))
  let stepCount = 0
  const session = (
    n: number,
    options: {
      contact: number
      status: Schemas['FlowSessionStatusEnum']
      source?: Schemas['FlowSessionSourceEnum']
      startedHoursAgo: number
      version?: number
      variables?: Record<string, unknown>
      steps: StepSpec[]
    },
  ): FlowSessionRecord => {
    const startMs = Date.parse(hoursAgo(options.startedHoursAgo))
    const steps = options.steps.map(([nodeId, status, detail], index) => {
      stepCount += 1
      return {
        id: `f1a90000-0000-4000-8000-${pad12(stepCount)}`,
        node_id: nodeId,
        node_type: types.get(nodeId) ?? 'send_message',
        status,
        detail,
        message_id: null,
        created_at: new Date(startMs + index * 70_000).toISOString(),
      }
    })
    const last = steps.at(-1)?.created_at ?? new Date(startMs).toISOString()
    const live = LIVE_FLOW_SESSION.includes(options.status)
    const conversation = conversationByContact[options.contact]
    return {
      workspaceId: ids.sharmaSweets,
      session: {
        id: `f1a50000-0000-4000-8000-${pad12(n)}`,
        flow: { id: flowIds.leadCapture, name: 'Lead capture' },
        version_number: options.version ?? 2,
        contact: flowContact(options.contact),
        conversation_id: conversationIdFor(conversation ?? n),
        status: options.status,
        source: options.source ?? 'trigger',
        current_node_id: options.steps.at(-1)?.[0] ?? 'start',
        variables: options.variables ?? {},
        wait_until: null,
        expires_at: live ? new Date(Date.parse(last) + 1440 * 60_000).toISOString() : null,
        ended_at: live ? null : last,
        created_at: new Date(startMs).toISOString(),
        updated_at: last,
        steps,
      },
    }
  }

  const askName: StepSpec = ['ask_name', 'succeeded', 'Asked: What is your name?']
  const started: StepSpec = ['start', 'succeeded', 'Started by the keyword “lead”.']
  const nameSaved = (i: number): StepSpec => ['ask_name', 'succeeded', `Saved “${indianName(i)}” to the contact name.`]
  const askCity: StepSpec = ['ask_city', 'succeeded', 'Asked: Which city are you in?']
  const citySaved = (city: string): StepSpec => ['ask_city', 'succeeded', `Saved “${city}” to the attribute city.`]
  const buttons: StepSpec = ['interest', 'succeeded', 'Sent 3 buttons: Products, Pricing, Talk to us.']
  const tapped = (title: string): StepSpec => ['interest', 'succeeded', `Customer tapped “${title}”.`]
  const assigned: StepSpec = ['assign_team', 'succeeded', 'Assigned the conversation to Priya Nair.']
  const thanks: StepSpec = ['thanks', 'succeeded', 'Sent the thank-you message.']
  const ended: StepSpec = ['end', 'succeeded', 'Flow finished.']

  const sessions: FlowSessionRecord[] = [
    session(1, {
      contact: 1,
      status: 'waiting_reply',
      startedHoursAgo: 0.4,
      steps: [started, askName, nameSaved(1), ['ask_city', 'waiting', 'Asked: Which city are you in? Waiting for the reply.']],
    }),
    session(2, {
      contact: 2,
      status: 'completed',
      startedHoursAgo: 3,
      variables: {},
      steps: [started, askName, nameSaved(2), askCity, citySaved('Jaipur'), buttons, tapped('Pricing'), ['pricing_info', 'succeeded', 'Sent the price list.'], assigned, thanks, ended],
    }),
    session(3, {
      contact: 5,
      status: 'waiting_reply',
      startedHoursAgo: 1.2,
      steps: [started, askName, nameSaved(5), askCity, citySaved('Pune'), ['interest', 'waiting', 'Sent 3 buttons. Waiting for a tap.']],
    }),
    session(4, {
      contact: 4,
      status: 'expired',
      startedHoursAgo: 52,
      steps: [started, ['ask_name', 'waiting', 'Asked: What is your name? No reply within 24 hours.']],
    }),
    session(5, {
      contact: 7,
      status: 'completed',
      source: 'rule',
      startedHoursAgo: 26,
      steps: [
        ['start', 'succeeded', 'Started by the rule “Welcome message”.'],
        askName,
        nameSaved(7),
        askCity,
        citySaved('Mumbai'),
        buttons,
        tapped('Talk to us'),
        assigned,
        thanks,
        ended,
      ],
    }),
    session(6, {
      contact: 8,
      status: 'handed_over',
      startedHoursAgo: 30,
      steps: [started, askName, nameSaved(8), askCity, citySaved('Delhi'), ['interest', 'waiting', 'Sent 3 buttons. Rohan Sharma replied from the inbox, so the flow stopped.']],
    }),
    session(7, {
      contact: 12,
      status: 'failed',
      startedHoursAgo: 75,
      version: 1,
      steps: [
        started,
        askName,
        nameSaved(12),
        buttons,
        tapped('Pricing'),
        ['pricing_info', 'failed', "Meta didn't accept the message because the 24-hour customer service window had closed (131047)."],
      ],
    }),
    session(8, {
      contact: 10,
      status: 'completed',
      source: 'test',
      startedHoursAgo: 200,
      version: 1,
      steps: [['start', 'succeeded', 'Started as a test by Rohan Sharma.'], askName, nameSaved(10), buttons, tapped('Products'), ['products_info', 'succeeded', 'Sent the product list.'], assigned, thanks, ended],
    }),
  ]
  return { flows, sessions }
}

export const ruleIds = {
  price: 'a17c0000-0000-4000-8000-000000000001',
  welcome: 'a17c0000-0000-4000-8000-000000000002',
  away: 'a17c0000-0000-4000-8000-000000000003',
  diwali: 'a17c0000-0000-4000-8000-000000000004',
} as const

function build() {
  const now = Date.now()
  const hoursAgo = (hours: number) => new Date(now - hours * 3_600_000).toISOString()
  const daysAgo = (days: number) => hoursAgo(days * 24)
  const rule = (fields: Omit<MockRule, 'created_at' | 'updated_at'> & { createdDaysAgo: number }): RuleRecord => {
    const { createdDaysAgo, ...rest } = fields
    return { workspaceId: ids.sharmaSweets, rule: { ...rest, created_at: daysAgo(createdDaysAgo), updated_at: daysAgo(Math.max(0, createdDaysAgo - 5)) } }
  }

  const rules: RuleRecord[] = [
    rule({
      id: ruleIds.price,
      name: 'PRICE keyword reply',
      is_active: true,
      trigger: 'keyword',
      keywords: ['price', 'rate list'],
      keyword_match: 'contains',
      phone_number_id: null,
      actions: [
        {
          type: 'send_text',
          config: {
            text: 'Namaste! This week’s prices: Kaju katli ₹1,200/kg, Motichoor laddoo ₹640/kg, Soan papdi ₹480/kg. Reply ORDER and our team will take it from there.',
          },
        },
      ],
      cooldown_minutes: 60,
      priority: 0,
      stop_processing: false,
      run_count: 58,
      last_triggered_at: hoursAgo(2),
      createdDaysAgo: 40,
    }),
    rule({
      id: ruleIds.welcome,
      name: 'Welcome message',
      is_active: true,
      trigger: 'new_contact',
      keywords: [],
      keyword_match: 'exact',
      phone_number_id: null,
      actions: [
        { type: 'send_text', config: { text: 'Welcome to Sharma Sweets! Tell us what you’re looking for, or reply PRICE for this week’s rate list.' } },
        { type: 'assign', config: { user_id: ids.priya } },
      ],
      cooldown_minutes: 0,
      priority: 1,
      stop_processing: false,
      run_count: 112,
      last_triggered_at: hoursAgo(5),
      createdDaysAgo: 38,
    }),
    rule({
      id: ruleIds.away,
      name: 'Away message',
      is_active: true,
      trigger: 'outside_business_hours',
      keywords: [],
      keyword_match: 'exact',
      phone_number_id: null,
      actions: [
        {
          type: 'send_text',
          config: { text: 'Thanks for your message! We’re open Monday to Saturday, 10 am to 7 pm. We’ll reply as soon as we open.' },
        },
      ],
      cooldown_minutes: 240,
      priority: 2,
      stop_processing: true,
      run_count: 31,
      last_triggered_at: hoursAgo(14),
      createdDaysAgo: 36,
    }),
    rule({
      id: ruleIds.diwali,
      name: 'Diwali order keyword',
      is_active: false,
      trigger: 'keyword',
      keywords: ['diwali', 'gift box'],
      keyword_match: 'exact',
      phone_number_id: null,
      actions: [
        {
          type: 'send_template',
          config: {
            template_id: seedTemplates[1].id,
            header_media_id: seedMediaFiles.picture.id,
            body_params: [
              { source: 'contact_field', value: 'name', fallback: 'there' },
              { source: 'static', value: '20 Oct', fallback: '' },
            ],
          },
        },
        { type: 'add_tags', config: { tag_ids: [seedTags[1].id] } },
      ],
      cooldown_minutes: 1440,
      priority: 3,
      stop_processing: false,
      run_count: 0,
      last_triggered_at: null,
      createdDaysAgo: 6,
    }),
  ]

  const hours = new Map<string, MockBusinessHours>([
    [ids.sharmaSweets, { enabled: true, schedule: [0, 1, 2, 3, 4, 5].map((day) => ({ day, start: '10:00', end: '19:00' })) }],
  ])

  const cycle = [rules[0].rule, rules[1].rule, rules[2].rule]
  const success: Record<string, string> = {
    [ruleIds.price]: 'Sent the price list reply.',
    [ruleIds.welcome]: 'Sent the welcome message and assigned the conversation to Priya.',
    [ruleIds.away]: 'Sent the away message.',
  }
  const runs: RunRecord[] = Array.from({ length: 25 }, (_, i) => {
    const source = cycle[i % cycle.length]
    const status: Schemas['AutomationRunStatusEnum'] = i % 7 === 3 ? 'skipped' : i % 11 === 5 ? 'failed' : 'succeeded'
    const detail =
      status === 'skipped'
        ? `Skipped: the rule already ran for this conversation in the last ${source.cooldown_minutes || 60} minutes.`
        : status === 'failed'
          ? "Meta didn't accept the reply because the 24-hour customer service window had closed (131047)."
          : success[source.id]
    const suffix = String(i + 1).padStart(12, '0')
    return {
      workspaceId: ids.sharmaSweets,
      run: {
        id: `b17c0000-0000-4000-8000-${suffix}`,
        rule: { id: source.id, name: source.name },
        conversation_id: `c0a1b2c3-d4e5-4f60-8a1b-${suffix}`,
        message_id: `d0a1b2c3-d4e5-4f60-8a1b-${suffix}`,
        status,
        detail,
        created_at: hoursAgo(i * 2.5 + 0.5),
      },
    }
  })

  const { flows, sessions } = buildFlows(hoursAgo)

  return { rules, hours, runs, flows, sessions }
}

let snapshot: { token: unknown; state: ReturnType<typeof build> } | null = null

export function automationState() {
  if (!snapshot || snapshot.token !== db.generation) snapshot = { token: db.generation, state: build() }
  return snapshot.state
}

export function hoursFor(workspaceId: string): MockBusinessHours {
  const { hours } = automationState()
  let entry = hours.get(workspaceId)
  if (!entry) {
    entry = { enabled: false, schedule: [] }
    hours.set(workspaceId, entry)
  }
  return entry
}

export function workspaceTimeZone(workspaceId: string): string {
  return db.workspaces.find((workspace) => workspace.id === workspaceId)?.time_zone || 'Asia/Kolkata'
}
