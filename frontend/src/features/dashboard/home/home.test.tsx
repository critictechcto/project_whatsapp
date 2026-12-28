import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Schemas } from '../../../api/types'
import { dispatch } from '../../../lib/realtime/registry'
import { db } from '../../../mocks/db'
import { server } from '../../../mocks/node'
import { daysAgo, ids } from '../../../mocks/seed'
import { errorResponse, http, paginate } from '../../../mocks/utils'
import { renderDashboard, signIn } from '../../../test/render'
import { mockOnboardingFlags, setMockWorkspaceGoals } from '../onboarding/mocks'
import { setMockMetaPaymentIssue } from '../analytics/mockMetaSpend'
import { campaignProgress, storeProgress, storeStepLabel, summarizeTemplates, tierLabel, trialDaysLeft } from './api'
import { metaPaymentStepKey } from './metaPaymentStep'

const home = `/app/w/${ids.sharmaSweets}`
const empty = { next: null, previous: null, results: [] }

const user = { id: ids.demoUser, email: 'demo@upchatz.com', full_name: 'Rohan Sharma' }

function campaign(overrides: Partial<Schemas['Campaign']> = {}): Schemas['Campaign'] {
  return {
    id: '9c1f5e2a-4b3d-4e6f-8a7b-0c1d2e3f4a51',
    name: 'Diwali early access',
    status: 'running',
    template: { id: 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d52', name: 'diwali_early_access', language: 'en', category: 'MARKETING' },
    phone_number: { id: ids.phoneMain, display_phone_number: '+91 98290 11223', verified_name: 'Sharma Sweets' },
    audience: { tag_ids: [], match: 'any', contact_ids: [] },
    variable_mapping: {},
    scheduled_at: null,
    started_at: daysAgo(1),
    completed_at: null,
    consent_attested: true,
    stats: { total: 200, skipped: 10, queued: 90, sent: 40, delivered: 40, read: 20, failed: 0, replied: 3 },
    estimated_cost: null,
    last_error: '',
    created_by: user,
    created_at: daysAgo(2),
    updated_at: daysAgo(1),
    ...overrides,
  } as Schemas['Campaign']
}

type HomeMocks = {
  campaigns?: 'empty' | 'sent' | 501
  automations?: 'empty' | 'some' | 501
  conversations?: 'counts' | 501
  subscription?: 'trial' | 501
  inviteSent?: boolean
  members?: number
  /** Order summary and store checklist; 404 keeps the commerce cards out of the older tests. */
  commerce?: CommerceMocks | 404
}

type CommerceMocks = {
  summary?: Schemas['OrderSummary'] | 409
  checklist?: Schemas['StoreChecklistItem'][] | 409
}

const checklistItems = (doneCount: number): Schemas['StoreChecklistItem'][] =>
  ['whatsapp_connected', 'products_added', 'payments_configured', 'order_templates_ready', 'alert_number_verified', 'store_enabled'].map((key, i) => ({
    key,
    done: i < doneCount,
    detail: key === 'payments_configured' ? 'Add Razorpay or Cashfree keys, or turn on cash on delivery.' : '',
  }))

const liveSummary: Schemas['OrderSummary'] = {
  today_count: 7,
  today_revenue_paise: 486_000,
  open_count: 5,
  needs_attention_count: 1,
  awaiting_payment_count: 2,
}

/** Commerce handlers for home tests only; the orders and store areas own the shared mocks. */
function mockCommerce(commerce: CommerceMocks | 404) {
  const notFound = () => errorResponse(404, 'not_found', 'Not found.')
  const notEnabled = () => errorResponse(409, 'commerce_not_enabled', 'Selling on WhatsApp is not available on this workspace.')
  const counter = { summaryCalls: 0 }
  let summary = commerce === 404 ? undefined : commerce.summary
  server.use(
    http.get('/api/v1/orders/summary/', ({ response }) => {
      counter.summaryCalls += 1
      if (commerce === 404) return response.untyped(notFound())
      if (summary === 409) return response.untyped(notEnabled())
      return response(200).json(summary ?? liveSummary)
    }),
    http.get('/api/v1/store/checklist/', ({ response }) => {
      if (commerce === 404) return response.untyped(notFound())
      if (commerce.checklist === 409) return response.untyped(notEnabled())
      return response(200).json({ items: commerce.checklist ?? checklistItems(6) })
    }),
  )
  return {
    counter,
    setSummary: (next: Schemas['OrderSummary']) => {
      summary = next
    },
  }
}

/**
 * Handlers for areas whose mocks aren't part of this branch. The members list is mocked here too:
 * the shared `/workspaces/{id}/` handler currently matches `/workspaces/members/` first.
 */
function useHomeMocks({
  campaigns = 'empty',
  automations = 'empty',
  conversations = 'counts',
  subscription = 'trial',
  inviteSent = false,
  members = 3,
  commerce = 404,
}: HomeMocks) {
  const commerceMocks = mockCommerce(commerce)
  const notImplemented = () => errorResponse(501, 'not_implemented', 'This endpoint is not available yet.')
  server.use(
    http.get('/api/v1/workspaces/members/', ({ request, response }) => {
      const results = Array.from({ length: members }, (_, i) => ({
        id: `membership-${i}`,
        role: i === 0 ? 'owner' : 'agent',
        created_at: daysAgo(10),
        user: { ...user, id: `user-${i}` },
      })) as Schemas['Membership'][]
      return response(200).json(paginate(request, results))
    }),
    http.get('/api/v1/campaigns/', ({ request, response }) => {
      if (campaigns === 501) return response.untyped(notImplemented())
      return response(200).json(paginate(request, campaigns === 'sent' ? [campaign()] : []))
    }),
    http.get('/api/v1/automations/rules/', ({ response }) => {
      if (automations === 501) return response.untyped(notImplemented())
      if (automations === 'empty') return response(200).json(empty)
      return response(200).json({
        ...empty,
        results: [
          {
            id: 'b2c3d4e5-f6a7-4b8c-9d0e-1f2a3b4c5d61',
            name: 'Price list keyword',
            is_active: true,
            trigger: 'keyword',
            keywords: ['price'],
            keyword_match: 'exact',
            phone_number_id: null,
            actions: [],
            cooldown_minutes: 0,
            priority: 0,
            stop_processing: false,
            run_count: 4,
            last_triggered_at: daysAgo(1),
            created_at: daysAgo(10),
            updated_at: daysAgo(1),
          },
        ],
      } as Schemas['PaginatedAutomationRuleList'])
    }),
    http.get('/api/v1/inbox/conversations/', ({ query, response }) => {
      if (conversations === 501) return response.untyped(notImplemented())
      const unassigned = query.get('assignee') === 'none'
      const count = unassigned ? 3 : 12
      const results = Array.from({ length: count }, (_, i) => ({ id: `conversation-${i}` })) as unknown as Schemas['Conversation'][]
      return response(200).json({ ...empty, results })
    }),
    http.get('/api/v1/billing/subscription/', ({ response }) => {
      if (subscription === 501) return response.untyped(notImplemented())
      return response(200).json({
        plan: { id: 'growth', name: 'Growth', monthly_price_paise: 0, annual_price_paise: 0, limits: { whatsapp_numbers: 1, members: 5, contacts: null }, features: [], first_month_offer: null },
        status: 'trialing',
        interval: 'monthly',
        trial_ends_at: new Date(Date.now() + 5.5 * 24 * 60 * 60 * 1000).toISOString(),
        current_period_start: null,
        current_period_end: null,
        cancel_at_period_end: false,
        provider: null,
        payment_mode: null,
        auto_renews: false,
        gst_rate_percent: 0,
        checkout_provider: 'cashfree',
        can_send: true,
        send_block_reason: null,
        trial_offer: { can_buy_trial: false, trial_unavailable_reason: 'not_needed', trial: null, purchased: false, trial_ends_at: null, offer: null, offer_used: false },
        next_charge: null,
        offer_month: null,
        scheduled_plan: null,
      } as Schemas['Subscription'])
    }),
    http.get('/api/v1/workspaces/invitations/', ({ response }) =>
      response(200).json(
        inviteSent
          ? ({ ...empty, results: [{ id: 'inv-1', email: 'meera@sharmasweets.in', role: 'agent', status: 'pending', invited_by: user, expires_at: daysAgo(-5), created_at: daysAgo(1) }] } as Schemas['PaginatedInvitationList'])
          : empty,
      ),
    ),
  )
  return commerceMocks
}

async function checklist() {
  await screen.findByRole('heading', { level: 1, name: 'Welcome, Rohan' }, { timeout: 10_000 })
  const heading = await screen.findByRole('heading', { level: 2, name: /Get started|You're all set/ })
  return heading.closest('section')!
}

describe('home checklist', () => {
  it('marks steps done from real data', async () => {
    useHomeMocks({})
    signIn()
    renderDashboard(home)
    const section = await checklist()

    await waitFor(() => expect(within(section).getByText('4 of 7 done')).toBeInTheDocument())
    const item = (title: string) => within(section).getByText(title).closest('li')!
    // Seeded: a number, contacts, templates, and other members in Sharma Sweets.
    for (const title of ['Connect WhatsApp', 'Add contacts', 'Create a template', 'Invite your team']) {
      expect(within(item(title)).getByLabelText('Done')).toBeInTheDocument()
    }
    expect(within(item('Send your first campaign')).getByLabelText('Not done')).toBeInTheDocument()
    expect(within(item('Send your first campaign')).getByRole('link', { name: /New campaign/ })).toHaveAttribute('href', `${home}/campaigns/new`)
    expect(within(item('Set up an automation')).getByLabelText('Not done')).toBeInTheDocument()
  })

  it('collapses once every step is done and can be reopened', async () => {
    useHomeMocks({ campaigns: 'sent', automations: 'some' })
    window.localStorage.setItem(metaPaymentStepKey(ids.sharmaSweets), 'done')
    signIn()
    const { user } = renderDashboard(home)
    await screen.findByRole('heading', { level: 1, name: 'Welcome, Rohan' }, { timeout: 10_000 })

    const toggle = await screen.findByRole('button', { name: 'Show steps' }, { timeout: 10_000 })
    expect(screen.getByRole('heading', { name: "You're all set" })).toBeInTheDocument()
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Connect WhatsApp')).not.toBeVisible()

    await user.click(toggle)
    expect(screen.getByRole('button', { name: 'Hide steps' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Connect WhatsApp')).toBeVisible()
  })

  it("can't tell a step's state when its endpoint isn't available", async () => {
    useHomeMocks({ automations: 501 })
    signIn()
    renderDashboard(home)
    const section = await checklist()
    const item = await waitFor(() => within(section).getByText('Set up an automation').closest('li')!)
    await waitFor(() => expect(within(item).getByLabelText("Couldn't check")).toBeInTheDocument())
  })

  it('orders steps for the sell goal with the store steps and why-lines', async () => {
    setMockWorkspaceGoals(ids.sharmaSweets, ['sell'])
    useHomeMocks({ commerce: { checklist: checklistItems(2) } })
    signIn()
    renderDashboard(home)
    const section = await checklist()
    await waitFor(() => expect(within(section).getByText('5 of 8 done')).toBeInTheDocument())
    const titles = within(section)
      .getAllByRole('listitem')
      .map((item) => item.querySelector('p')?.textContent)
    expect(titles).toEqual(['Connect WhatsApp', 'Add a payment method in WhatsApp Manager', 'Add products', 'Set up payments', 'Turn on your store', 'Add contacts', 'Create a template', 'Invite your team'])
    const payments = within(section).getAllByText('Set up payments')[0].closest('li')!
    expect(within(payments).getByText(/money never passes through us/)).toBeInTheDocument()
    expect(within(payments).getByRole('link', { name: /Set up payments/ })).toHaveAttribute('href', `${home}/store/payments`)
  })

  it('drops the store steps when commerce is not available', async () => {
    setMockWorkspaceGoals(ids.sharmaSweets, ['sell'])
    useHomeMocks({ commerce: { checklist: 409, summary: 409 } })
    signIn()
    renderDashboard(home)
    const section = await checklist()
    await waitFor(() => expect(within(section).getByText('4 of 5 done')).toBeInTheDocument())
    expect(within(section).queryByText('Add products')).not.toBeInTheDocument()
  })

  it('hides the checklist for this person', async () => {
    useHomeMocks({})
    signIn()
    const { user } = renderDashboard(home)
    const section = await checklist()
    await user.click(within(section).getByRole('button', { name: 'Hide checklist' }))
    await waitFor(() => expect(screen.queryByRole('heading', { level: 2, name: 'Get started' })).not.toBeInTheDocument())
    const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)!
    await waitFor(() => expect(mockOnboardingFlags(membership).checklist_dismissed).toBe(true))
  })

  it('pops a check only for a step that turns done while open', async () => {
    useHomeMocks({})
    signIn()
    const { queryClient } = renderDashboard(home)
    const section = await checklist()
    await waitFor(() => expect(within(section).getByText('4 of 7 done')).toBeInTheDocument())
    expect(section.querySelector('.check-pop')).toBeNull()

    useHomeMocks({ automations: 'some' })
    await act(() => queryClient.invalidateQueries())
    const item = within(section).getByText('Set up an automation').closest('li')!
    await waitFor(() => expect(within(item).getByLabelText('Done')).toHaveClass('check-pop'))
    expect(section.querySelectorAll('.check-pop')).toHaveLength(1)
  })
})

describe('Meta payment method step', () => {
  const stepTitle = 'Add a payment method in WhatsApp Manager'

  it('explains the step, links out and is only ever marked done by hand', async () => {
    useHomeMocks({})
    signIn()
    const { user } = renderDashboard(home)
    const section = await checklist()
    await waitFor(() => expect(within(section).getByText('4 of 7 done')).toBeInTheDocument())

    const item = within(section).getByText(stepTitle).closest('li')!
    // No payment issue reported, yet the step stays to do: that isn't proof of a payment method.
    expect(within(item).getByLabelText('Not done')).toBeInTheDocument()
    expect(within(item).getByText(/Meta bills its charges to your own WhatsApp Business Account/)).toBeInTheDocument()
    expect(within(item).getByText(/Meta may stop delivering your messages, and under some of Meta’s rules replies too/)).toBeInTheDocument()
    expect(within(item).getByText(/Indian accounts must be billed in INR from 1 January 2027/)).toBeInTheDocument()
    const link = within(item).getByRole('link', { name: /Open WhatsApp Manager/ })
    expect(link).toHaveAttribute('href', 'https://business.facebook.com/wa/manage/')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')

    await user.click(within(item).getByRole('button', { name: 'Mark as done' }))
    await waitFor(() => expect(within(item).getByLabelText('Done')).toBeInTheDocument())
    expect(within(section).getByText('5 of 7 done')).toBeInTheDocument()
    expect(window.localStorage.getItem(metaPaymentStepKey(ids.sharmaSweets))).toBe('done')
    expect(within(item).queryByRole('link', { name: /Open WhatsApp Manager/ })).not.toBeInTheDocument()

    await user.click(within(item).getByRole('button', { name: 'Mark as not done' }))
    await waitFor(() => expect(within(item).getByLabelText('Not done')).toBeInTheDocument())
    expect(window.localStorage.getItem(metaPaymentStepKey(ids.sharmaSweets))).toBeNull()
  })

  it('still works when browser storage is unavailable', async () => {
    useHomeMocks({})
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    try {
      signIn()
      const { user } = renderDashboard(home)
      const section = await checklist()
      const item = await waitFor(() => within(section).getByText(stepTitle).closest('li')!)
      await user.click(within(item).getByRole('button', { name: 'Mark as done' }))
      await waitFor(() => expect(within(item).getByLabelText('Done')).toBeInTheDocument())
    } finally {
      getItem.mockRestore()
      setItem.mockRestore()
    }
  })
})

describe('Meta charges on home', () => {
  it("shows this month's estimate and no payment banner by default", async () => {
    useHomeMocks({})
    signIn()
    renderDashboard(home)
    const card = (await screen.findByRole('heading', { name: 'Meta charges this month' }, { timeout: 10_000 })).closest('section')!
    await waitFor(() => expect(within(card).getByText(/^₹[\d,]+\.\d{2}$/)).toBeInTheDocument())
    expect(within(card).getByText(/of 1,000 free service replies used/)).toBeInTheDocument()
    expect(within(card).getByText(/Meta bills your WhatsApp Business Account directly/)).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: /Details/ })).toHaveAttribute('href', `${home}/analytics?tab=meta`)
    expect(screen.queryByText(/Meta stopped delivering some messages/)).not.toBeInTheDocument()
  })

  it('shows a payment banner without a dismiss button when Meta refused messages', async () => {
    useHomeMocks({})
    setMockMetaPaymentIssue(ids.sharmaSweets, 4)
    signIn()
    renderDashboard(home)
    const banner = (await screen.findByText(/Meta stopped delivering some messages because of a payment issue/, undefined, { timeout: 10_000 })).closest(
      '[role="alert"]',
    )!
    expect(within(banner as HTMLElement).getByText(/4 messages failed for this reason in the last 7 days/)).toBeInTheDocument()
    const link = within(banner as HTMLElement).getByRole('link', { name: /Open WhatsApp Manager/ })
    expect(link).toHaveAttribute('href', 'https://business.facebook.com/wa/manage/')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(within(banner as HTMLElement).queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('home overview cards', () => {
  it('shows counts, campaign progress and trial days from list endpoints', async () => {
    useHomeMocks({ campaigns: 'sent' })
    signIn()
    renderDashboard(home)

    const conversations = (await screen.findByRole('heading', { name: 'Conversations' }, { timeout: 10_000 })).closest('section')!
    await waitFor(() => expect(within(conversations).getByText('12')).toBeInTheDocument())
    expect(within(conversations).getByText('3')).toBeInTheDocument()

    const campaigns = screen.getByRole('heading', { name: 'Recent campaigns' }).closest('section')!
    await waitFor(() => expect(within(campaigns).getByText('Diwali early access')).toBeInTheDocument())
    expect(within(campaigns).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '55')

    const plan = screen.getByRole('heading', { name: 'Plan' }).closest('section')!
    await waitFor(() => expect(within(plan).getByText('6 days left in your trial.')).toBeInTheDocument())

    const connection = screen.getByRole('heading', { name: 'WhatsApp connection' }).closest('section')!
    await waitFor(() => expect(within(connection).getByText('+91 98290 11223')).toBeInTheDocument())
    expect(within(connection).getByText('High quality')).toBeInTheDocument()
  })

  it('hides cards whose endpoint answers 501', async () => {
    useHomeMocks({ conversations: 501, subscription: 501, campaigns: 501 })
    signIn()
    renderDashboard(home)
    await screen.findByRole('heading', { name: 'WhatsApp connection' }, { timeout: 10_000 })
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Templates' })).toBeInTheDocument())
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Conversations' })).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'Recent campaigns' })).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'Plan' })).not.toBeInTheDocument()
    })
  })

  it('counts invitations for the team step', async () => {
    useHomeMocks({ inviteSent: true, members: 1 })
    signIn()
    renderDashboard(`/app/w/${ids.kaveriClinic}`)
    await screen.findByRole('heading', { level: 1, name: 'Welcome, Rohan' }, { timeout: 10_000 })
    const section = (await screen.findByRole('heading', { level: 2, name: 'Get started' })).closest('section')!
    const item = within(section).getByText('Invite your team').closest('li')!
    await waitFor(() => expect(within(item).getByLabelText('Done')).toBeInTheDocument())
  })
})

async function commerceCard(name: 'Orders today' | 'Store setup') {
  return (await screen.findByRole('heading', { level: 2, name }, { timeout: 10_000 })).closest('section')!
}

describe('home commerce cards', () => {
  it('shows today’s orders and the next store setup step', async () => {
    useHomeMocks({ commerce: { checklist: checklistItems(2) } })
    signIn()
    renderDashboard(home)

    const orders = await commerceCard('Orders today')
    await waitFor(() => expect(within(orders).getByText('₹4,860')).toBeInTheDocument())
    expect(within(orders).getByRole('link', { name: /7\s*Orders/ })).toHaveAttribute('href', `${home}/orders`)
    expect(within(orders).getByRole('link', { name: /5\s*Open/ })).toHaveAttribute('href', `${home}/orders?stage=open`)
    expect(within(orders).getByRole('link', { name: /1\s*Needs attention/ })).toHaveAttribute('href', `${home}/orders?status=needs_attention`)
    expect(within(orders).getByRole('link', { name: /2\s*Awaiting payment/ })).toBeInTheDocument()

    const store = await commerceCard('Store setup')
    expect(within(store).getByText('2 of 6 done')).toBeInTheDocument()
    expect(within(store).getByRole('progressbar', { name: 'Store setup progress' })).toHaveAttribute('aria-valuenow', '2')
    expect(within(store).getByText('Set up payments')).toBeInTheDocument()
    expect(within(store).getByText('Add Razorpay or Cashfree keys, or turn on cash on delivery.')).toBeInTheDocument()
    expect(within(store).getByRole('link', { name: /Continue setup/ })).toHaveAttribute('href', `${home}/store`)
  })

  it('refreshes orders today on realtime order frames', async () => {
    const mocks = useHomeMocks({ commerce: {} })
    signIn()
    renderDashboard(home)

    const orders = await commerceCard('Orders today')
    await waitFor(() => expect(within(orders).getByRole('link', { name: /7\s*Orders/ })).toBeInTheDocument())
    // A finished checklist hides the store setup card.
    expect(screen.queryByRole('heading', { name: 'Store setup' })).not.toBeInTheDocument()

    mocks.setSummary({ ...liveSummary, today_count: 8, today_revenue_paise: 540_000 })
    const calls = mocks.counter.summaryCalls
    act(() =>
      dispatch({ v: 1, type: 'order.created', workspace_id: ids.sharmaSweets, data: { order_id: 'order-1', number: 'SS-1043', status: 'confirmed' } }),
    )
    await waitFor(() => expect(within(orders).getByRole('link', { name: /8\s*Orders/ })).toBeInTheDocument())
    expect(within(orders).getByText('₹5,400')).toBeInTheDocument()

    mocks.setSummary({ ...liveSummary, today_count: 8, today_revenue_paise: 540_000, awaiting_payment_count: 0 })
    act(() =>
      dispatch({
        v: 1,
        type: 'order.updated',
        workspace_id: ids.sharmaSweets,
        data: { order_id: 'order-1', status: 'confirmed', payment_status: 'paid' },
      }),
    )
    await waitFor(() => expect(within(orders).getByRole('link', { name: /0\s*Awaiting payment/ })).toBeInTheDocument())
    expect(mocks.counter.summaryCalls).toBeGreaterThanOrEqual(calls + 2)
  })

  it('hides both cards when commerce is not available', async () => {
    useHomeMocks({ commerce: { summary: 409, checklist: 409 } })
    signIn()
    renderDashboard(home)
    await screen.findByRole('heading', { name: 'WhatsApp connection' }, { timeout: 10_000 })
    await waitFor(() => expect(screen.getByText('+91 98290 11223')).toBeInTheDocument())
    expect(screen.queryByRole('heading', { name: 'Orders today' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Store setup' })).not.toBeInTheDocument()
  })

  it('keeps a quiet orders card out while the store is off', async () => {
    useHomeMocks({
      commerce: {
        checklist: checklistItems(1),
        summary: { today_count: 0, today_revenue_paise: 0, open_count: 0, needs_attention_count: 0, awaiting_payment_count: 0 },
      },
    })
    signIn()
    renderDashboard(home)
    const store = await commerceCard('Store setup')
    expect(await within(store).findByText('Add products', {}, { timeout: 10_000 })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Orders today' })).not.toBeInTheDocument())
  })

  it('shows viewers store progress without edit links', async () => {
    db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)!.role = 'viewer'
    useHomeMocks({ commerce: { checklist: checklistItems(3) } })
    signIn()
    renderDashboard(home)

    const store = await commerceCard('Store setup')
    await waitFor(() => expect(within(store).getByText('3 of 6 done')).toBeInTheDocument())
    expect(within(store).getByText('Prepare order update templates')).toBeInTheDocument()
    expect(within(store).getByText('An admin can finish setting up the store.')).toBeInTheDocument()
    expect(within(store).queryByRole('link')).not.toBeInTheDocument()
  })
})

describe('home helpers', () => {
  it('summarises store checklist progress', () => {
    expect(storeProgress(checklistItems(2))).toMatchObject({ done: 2, total: 6, storeEnabled: false, next: { key: 'payments_configured' } })
    expect(storeProgress(checklistItems(6))).toMatchObject({ done: 6, next: null, storeEnabled: true })
    expect(storeStepLabel('alert_number_verified')).toBe('Verify your order alert number')
    expect(storeStepLabel('gst_details_added')).toBe('Gst details added')
  })

  it('computes progress, trial days, tiers and template counts', () => {
    expect(campaignProgress({ total: 0, skipped: 0, queued: 0, sent: 0, delivered: 0, read: 0, failed: 0, replied: 0 }).percent).toBe(0)
    expect(trialDaysLeft('2026-09-12T00:00:00Z', Date.parse('2026-09-10T12:00:00Z'))).toBe(2)
    expect(trialDaysLeft('2026-09-01T00:00:00Z', Date.parse('2026-09-10T12:00:00Z'))).toBe(0)
    expect(tierLabel('TIER_1K')).toBe('1K')
    expect(tierLabel('TIER_UNLIMITED')).toBe('Unlimited')
    expect(tierLabel('')).toBeNull()
    expect(summarizeTemplates([{ status: 'APPROVED' }, { status: 'PAUSED' }, { status: 'DELETED' }], false)).toMatchObject({
      total: 2,
      approved: 1,
      attention: 1,
    })
  })
})
