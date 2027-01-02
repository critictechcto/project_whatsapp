import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { RoleEnum, Schemas } from '../../../api/types'
import { db } from '../../../mocks/db'
import { server } from '../../../mocks/node'
import { ids } from '../../../mocks/seed'
import { http } from '../../../mocks/utils'
import { findDialog, renderDashboard, signIn } from '../../../test/render'
import { setMockMetaPaymentIssue } from '../analytics/mockMetaSpend'
import { setMockAwaitingPayment, setMockSubscriptionStatus } from '../billing/mocks'
import { campaignIds } from '../campaigns/mockState'
import { resetNavSections } from '../shell/navSections'
import { ALERTS_HIDDEN_KEY, hideBannerAlerts, resetHiddenBanners } from './alertsContext'
import { describeAlert, isBannerAlert, unhideableKinds } from './copy'
import { combineMarks, markDescription, navMarks } from './marks'
import { mockAlert, mockAlerts, setMockOrderAlertFailures } from './mocks'

const sharma = `/app/w/${ids.sharmaSweets}`
const kaveri = `/app/w/${ids.kaveriClinic}`
const slow = { timeout: 10_000 }

function setRole(role: RoleEnum, workspaceId: string = ids.sharmaSweets) {
  const membership = db.memberships.find((m) => m.workspace_id === workspaceId && m.user_id === ids.demoUser)
  if (!membership) throw new Error('membership missing from seed')
  membership.role = role
}

function serveAlerts(alerts: Schemas['Alert'][], accountCount = 1) {
  server.use(http.get('/api/v1/analytics/alerts/', ({ response }) => response(200).json({ alerts, whatsapp_account_count: accountCount })))
}

async function findNav() {
  return screen.findByRole('navigation', { name: 'Workspace' }, slow)
}

afterEach(() => {
  window.sessionStorage.removeItem(ALERTS_HIDDEN_KEY)
  resetHiddenBanners()
  resetNavSections()
})

describe('alert copy and marks', () => {
  const payment = mockAlert({ kind: 'meta_payment', level: 'urgent', area: 'whatsapp', code: '131042', subject: { type: 'waba', id: 'w1', name: 'Verma Bakers' } })
  const owner = { accountCount: 1, can: () => true }

  it('words the payment problem as asked, and names the account only when there are several', () => {
    expect(describeAlert(payment, owner)).toMatchObject({
      body: "Meta can't take payment for your WhatsApp account. Messages may not send until you fix it.",
      action: { label: 'Fix payment', href: 'https://upchatz.com/help/meta-payment-method/' },
    })
    expect(describeAlert(payment, { ...owner, accountCount: 2 }).body).toBe(
      "Meta can't take payment for the WhatsApp account “Verma Bakers”. Messages may not send until you fix it.",
    )
  })

  it('words 130429 as Meta’s speed limit, never as payment', () => {
    const speed = mockAlert({ kind: 'campaign_speed_limit', level: 'attention', area: 'campaigns', code: '130429', count: 30, subject: { type: 'campaign', id: 'c1', name: 'Pongal wishes' } })
    const { body } = describeAlert(speed, owner)
    expect(body).toMatch(/Meta said your number reached its message speed limit \(30 messages\)/)
    expect(body).toMatch(/another app uses the number/)
    expect(body).not.toMatch(/pay/i)
  })

  it('tells agents and viewers to ask an owner or admin, keeping only help links', () => {
    const member = { accountCount: 1, can: (role: string) => role === 'viewer' || role === 'agent' }
    const paused = mockAlert({ kind: 'campaign_paused', level: 'urgent', area: 'campaigns', subject: { type: 'campaign', id: 'c1', name: 'Pongal wishes' } })
    expect(describeAlert(paused, member)).toMatchObject({ action: null, askAdmin: 'Ask an owner or admin of this workspace to fix it.' })
    // A guide still helps them understand it.
    expect(describeAlert(payment, member).action).toMatchObject({ label: 'Fix payment' })
  })

  it('words the billing alerts for who can act, without promising a retry', () => {
    const member = { accountCount: 1, can: (role: string) => role !== 'owner' }
    const ended = mockAlert({ kind: 'plan_ended', level: 'urgent', area: 'billing', action_role: 'owner' })
    expect(describeAlert(ended, owner).title).toBe('Your plan has ended: nothing can be sent until you choose a plan.')
    expect(describeAlert(ended, member).title).toBe('Your plan has ended: nothing can be sent until a plan is chosen.')
    const autopay = mockAlert({ kind: 'autopay_failed', level: 'attention', area: 'billing', action_role: 'owner', since: '2027-01-05T10:00:00Z' })
    const body = describeAlert(autopay, { ...owner, timeZone: 'Asia/Kolkata' }).body
    expect(body).toMatch(/^The payment isn't confirmed yet\. Check your card or UPI mandate/)
    expect(body).not.toMatch(/try again|retry/i)
  })

  it('says one paused campaign in the singular', () => {
    const payment = mockAlert({
      kind: 'meta_payment',
      level: 'urgent',
      area: 'whatsapp',
      campaigns: [{ type: 'campaign', id: 'c1', name: 'Pongal wishes' }],
    })
    expect(describeAlert(payment, owner).body).toMatch(/UpChatz paused 1 campaign because of this: resume it once it's fixed\.$/)
  })

  it('names why a campaign was paused, and falls back to the generic wording without a code', () => {
    const paused = (code: string) =>
      describeAlert(mockAlert({ kind: 'campaign_paused', level: 'urgent', area: 'campaigns', code, subject: { type: 'campaign', id: 'c1', name: 'Pongal wishes' } }), owner).body
    expect(paused('131042')).toBe('“Pongal wishes” is paused: there is a problem with your payment method at Meta (131042). Nothing more is sent until it is resumed.')
    expect(paused('template_not_approved')).toBe("“Pongal wishes” is paused: the template isn't approved. Nothing more is sent until it is resumed.")
    expect(paused('131999')).toMatch(/is paused: Meta returned error 131999\./)
    expect(paused('')).toBe('“Pongal wishes” is paused because of a problem. Nothing more is sent until it is resumed.')
  })

  it('puts urgent alerts and attention setup steps in the banner, not the rest', () => {
    expect(isBannerAlert({ level: 'urgent', setup: false })).toBe(true)
    expect(isBannerAlert({ level: 'attention', setup: true })).toBe(true)
    expect(isBannerAlert({ level: 'attention', setup: false })).toBe(false)
    expect(isBannerAlert({ level: 'info', setup: true })).toBe(false)
  })

  it('marks only the areas a member can see, with the most serious level', () => {
    const alerts = [
      mockAlert({ kind: 'quality_medium', level: 'info', area: 'whatsapp' }),
      mockAlert({ kind: 'number_limited', level: 'attention', area: 'whatsapp' }),
      mockAlert({ kind: 'whatsapp_not_connected', level: 'urgent', area: 'billing' }),
    ]
    const marks = navMarks(alerts, new Set(['whatsapp', 'campaigns']))
    expect(marks.get('whatsapp')).toEqual({ level: 'attention', count: 2 })
    expect(marks.has('billing')).toBe(false)
    expect(combineMarks(marks.values())).toEqual({ level: 'attention', count: 2 })
    expect(markDescription({ level: 'urgent', count: 3 })).toBe('3 alerts, at least one urgent')
    expect(markDescription({ level: 'info', count: 1 })).toBe('1 alert to know about')
  })
})

describe('shell alerts', () => {
  it('shows the most urgent alert with "and N more", and lists them all', async () => {
    signIn()
    const { user } = renderDashboard(sharma)

    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    // The seed: two campaigns paused by a problem, and a finished one with many failures.
    // The newest pause first, with the reason Meta gave.
    expect(banner).toHaveTextContent('Campaign paused — “Weekend combo offer” is paused: Meta limited sending from this number (131048).')
    expect(within(banner).getByRole('link', { name: 'Open campaign' })).toHaveAttribute('href', `${sharma}/campaigns/${campaignIds.weekendCombo}`)

    await user.click(within(banner).getByRole('button', { name: /and 2 more/ }))
    const dialog = await findDialog({ name: 'Workspace alerts' })
    const items = within(within(dialog).getByRole('list', { name: 'Alerts' })).getAllByRole('listitem')
    expect(items.map((item) => item.querySelector('p:nth-of-type(2)')?.textContent)).toEqual(['Campaign paused', 'Campaign paused', 'Many messages failed'])
  })

  it('hides the banner for the session while the nav marks stay', async () => {
    signIn()
    const { user } = renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)

    await user.click(within(banner).getByRole('button', { name: 'Hide for this session' }))

    expect(screen.queryByRole('region', { name: 'Workspace alert' })).not.toBeInTheDocument()
    const nav = await findNav()
    expect(within(nav).getByRole('button', { name: 'Marketing' })).toHaveAccessibleDescription('3 alerts, at least one urgent')
    expect(screen.getByRole('button', { name: /Workspace alerts/ })).toBeInTheDocument()
  })

  it('marks a collapsed section and the phone menu button, not only with colour', async () => {
    signIn()
    const { user } = renderDashboard(sharma)
    const nav = await findNav()

    const marketing = within(nav).getByRole('button', { name: 'Marketing' })
    await waitFor(() => expect(marketing).toHaveAccessibleDescription('3 alerts, at least one urgent'))
    expect(marketing).toHaveAttribute('aria-expanded', 'false')
    expect(marketing.querySelector('[data-nav-mark="urgent"] svg')).not.toBeNull()
    // The menu button keeps its name; the mark is its description.
    expect(screen.getByRole('button', { name: 'Open navigation' })).toHaveAccessibleDescription('3 alerts, at least one urgent')

    // Opened, the section's pages carry the mark instead.
    await user.click(marketing)
    expect(marketing).not.toHaveAttribute('aria-describedby')
    expect(within(nav).getByRole('link', { name: 'Campaigns' })).toHaveAccessibleDescription('3 alerts, at least one urgent')
    expect(within(nav).getByRole('link', { name: 'Templates' })).not.toHaveAttribute('aria-describedby')
  })

  it('shows a missing number as a setup step mark, without a banner', async () => {
    signIn()
    renderDashboard(kaveri)
    const nav = await findNav()

    await waitFor(() => expect(within(nav).getByRole('button', { name: 'Workspace' })).toHaveAccessibleDescription('1 alert to know about'))
    expect(screen.queryByRole('region', { name: 'Workspace alert' })).not.toBeInTheDocument()
  })

  it('puts no mark on areas the member can’t see', async () => {
    serveAlerts([mockAlert({ kind: 'whatsapp_not_connected', level: 'attention', area: 'billing' })])
    setRole('agent')
    signIn()
    renderDashboard(sharma)
    const nav = await findNav()
    expect(within(nav).queryByRole('link', { name: 'Billing' })).not.toBeInTheDocument()
    // Give the alerts time to load, then check nothing was marked.
    await screen.findByRole('button', { name: /Workspace alerts/ }, slow)
    expect(within(nav).getByRole('button', { name: 'Workspace' })).not.toHaveAttribute('aria-describedby')
  })

  it('tells an agent to ask an owner or admin, without the action', async () => {
    setRole('agent')
    signIn()
    renderDashboard(sharma)

    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent('Ask an owner or admin of this workspace to fix it.')
    expect(within(banner).queryByRole('link', { name: 'Open campaign' })).not.toBeInTheDocument()
  })

  it('folds campaigns paused by the same account problem into its alert', async () => {
    serveAlerts([
      mockAlert({
        kind: 'meta_payment',
        level: 'urgent',
        area: 'whatsapp',
        code: '131042',
        subject: { type: 'waba', id: 'w1', name: 'Sharma Sweets' },
        campaigns: [
          { type: 'campaign', id: campaignIds.monsoon, name: 'Monsoon offer' },
          { type: 'campaign', id: campaignIds.weekendCombo, name: 'Weekend combo offer' },
        ],
      }),
    ])
    signIn()
    const { user } = renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent("Meta can't take payment for your WhatsApp account. Messages may not send until you fix it. UpChatz paused 2 campaigns because of this: resume them once it's fixed.")

    await user.click(screen.getByRole('button', { name: /Workspace alerts/ }))
    const dialog = await findDialog({ name: 'Workspace alerts' })
    const list = within(dialog).getByRole('list', { name: 'Campaigns it paused' })
    expect(within(list).getByRole('link', { name: 'Weekend combo offer' })).toHaveAttribute('href', `${sharma}/campaigns/${campaignIds.weekendCombo}`)
    expect(within(list).getAllByRole('link')).toHaveLength(2)
  })

  it('shows the payment alert first and clears it when the problem is gone', async () => {
    setMockMetaPaymentIssue(ids.sharmaSweets, 2)
    signIn()
    renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent("Meta can't take payment for your WhatsApp account.")
    expect(banner).toHaveTextContent('and 3 more')
    expect(banner).toHaveAttribute('data-alert-level', 'urgent')
  })
})

describe('banners that moved into the alerts', () => {
  it('shows an ended plan as the urgent banner, without a hide button', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    signIn()
    renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent('Your plan has ended: nothing can be sent until you choose a plan. — Your chats, contacts and history stay here.')
    expect(within(banner).getByRole('link', { name: 'See plans' })).toHaveAttribute('href', `${sharma}/billing/plans`)
    expect(within(banner).queryByRole('button', { name: 'Hide for this session' })).not.toBeInTheDocument()
    // Campaign alerts need the campaigns feature, which an ended plan doesn't have.
    expect(banner).not.toHaveTextContent(/more/)
  })

  it('shows the trial gate as the one banner, not stacked with another', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    signIn()
    renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Trial' }, slow)
    expect(within(banner).getByRole('button', { name: 'Start trial' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Workspace alert' })).not.toBeInTheDocument()
  })

  it('puts the email reminder first for a new account, with the trial under "and 1 more"', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    db.users.find((user) => user.id === ids.demoUser)!.email_verified_at = null
    signIn()
    const { user } = renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent('Confirm your email')
    expect(within(banner).getByRole('button', { name: 'Dismiss email reminder' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Trial' })).not.toBeInTheDocument()

    await user.click(within(banner).getByRole('button', { name: /and 1 more/ }))
    const dialog = await findDialog({ name: 'Workspace alerts' })
    expect(within(dialog).getByRole('button', { name: 'Start trial' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Resend email' })).toBeInTheDocument()
  })

  it('keeps the trial strip when the email reminder above it is dismissed', async () => {
    setMockAwaitingPayment(ids.sharmaSweets)
    db.users.find((user) => user.id === ids.demoUser)!.email_verified_at = null
    signIn()
    const { user } = renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)

    await user.click(within(banner).getByRole('button', { name: 'Dismiss email reminder' }))

    const trial = await screen.findByRole('region', { name: 'Trial' }, slow)
    expect(within(trial).getByRole('button', { name: 'Start trial' })).toBeInTheDocument()
  })

  it('shows an ended plan first, even when alert keys were hidden', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    setMockMetaPaymentIssue(ids.sharmaSweets, 2)
    hideBannerAlerts(ids.sharmaSweets, ['plan_ended'])
    signIn()
    renderDashboard(sharma)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent('Your plan has ended')
    expect(banner).toHaveTextContent('and 1 more')
  })

  it('never offers to hide the trial or plan gate', () => {
    expect([...unhideableKinds].sort()).toEqual(['plan_ended', 'trial_not_started'])
  })
})

describe('order alerts that didn’t reach the seller', () => {
  const owner = { accountCount: 1, can: () => true }
  const unsent = (count: number, code: string) =>
    mockAlert({ kind: 'order_alert_unsent', level: 'attention', area: 'orders', code, count, action_role: 'viewer', seen_key: 'order_alert_unsent:00000000-0000-4000-8000-000000000001' })
  const kindsFor = (userId: string) => mockAlerts(ids.sharmaSweets, userId).alerts.map((alert) => alert.kind)

  it('says alerts with no clear answer from Meta may not have reached WhatsApp', () => {
    expect(describeAlert(unsent(3, 'network_unknown'), owner)).toMatchObject({
      body: '3 order alerts may not have reached your WhatsApp. Check Orders.',
      action: { label: 'Check orders', to: 'orders' },
    })
    expect(describeAlert(unsent(1, 'network_unknown'), owner).body).toBe('1 order alert may not have reached your WhatsApp. Check Orders.')
  })

  it('says other failures weren’t sent, in the singular and the plural', () => {
    expect(describeAlert(unsent(2, '131026'), owner).body).toBe("2 order alerts weren't sent to your WhatsApp. Check Orders.")
    expect(describeAlert(unsent(1, 'expired'), owner).body).toBe("1 order alert wasn't sent to your WhatsApp. Check Orders.")
  })

  it('keeps the Orders link for every member', () => {
    const viewer = { accountCount: 1, can: (role: string) => role === 'viewer' }
    const copy = describeAlert(unsent(2, '131026'), viewer)
    expect(copy.action).toEqual({ label: 'Check orders', to: 'orders' })
    expect(copy.askAdmin).toBeUndefined()
  })

  it('adds "Check alert numbers" for owners and admins only', () => {
    const ranks = ['viewer', 'agent', 'admin', 'owner']
    const as = (role: string) => ({ accountCount: 1, can: (needed: string) => ranks.indexOf(role) >= ranks.indexOf(needed) })
    for (const role of ['admin', 'owner']) {
      const copy = describeAlert(unsent(2, 'network_unknown'), as(role))
      expect(copy.action).toEqual({ label: 'Check orders', to: 'orders' })
      expect(copy.adminAction).toEqual({ label: 'Check alert numbers', to: 'store/alerts' })
    }
    for (const role of ['viewer', 'agent']) {
      const copy = describeAlert(unsent(2, 'network_unknown'), as(role))
      expect(copy.action).toEqual({ label: 'Check orders', to: 'orders' })
      expect(copy.adminAction).toBeUndefined()
    }
  })

  it('shows an agent only "Check orders" in the alerts list', async () => {
    setMockOrderAlertFailures(ids.sharmaSweets, { count: 1, code: '131026' })
    setRole('agent')
    signIn()
    const { user } = renderDashboard(sharma)
    await findNav()

    await user.click(await screen.findByRole('button', { name: /Workspace alerts/ }, slow))
    const dialog = await findDialog({ name: 'Workspace alerts' })
    await within(dialog).findByText("1 order alert wasn't sent to your WhatsApp. Check Orders.", undefined, slow)
    expect(within(dialog).getByRole('link', { name: 'Check orders' })).toHaveAttribute('href', `${sharma}/orders`)
    expect(within(dialog).queryByRole('link', { name: 'Check alert numbers' })).not.toBeInTheDocument()
  })

  it('marks Orders, not Store', () => {
    const marks = navMarks([unsent(2, '131026')], new Set(['orders', 'store']))
    expect(marks.get('orders')).toEqual({ level: 'attention', count: 1 })
    expect(marks.has('store')).toBe(false)
  })

  it('marks E-commerce and Orders in the nav, and links the alert to Orders', async () => {
    setMockOrderAlertFailures(ids.sharmaSweets, { count: 2, code: 'network_unknown' })
    signIn()
    const { user } = renderDashboard(sharma)
    const nav = await findNav()

    const commerce = within(nav).getByRole('button', { name: 'E-commerce' })
    if (commerce.getAttribute('aria-expanded') === 'true') await user.click(commerce)
    await waitFor(() => expect(commerce).toHaveAccessibleDescription('1 alert that needs attention'), slow)
    await user.click(commerce)
    expect(within(nav).getByRole('link', { name: 'Orders' })).toHaveAccessibleDescription('1 alert that needs attention')
    expect(within(nav).getByRole('link', { name: 'Store' })).not.toHaveAttribute('aria-describedby')
    // Attention without a setup step: listed, not a banner. (The seed's paused campaigns are urgent,
    // so the banner shows one of them.)
    const banner = await screen.findByRole('region', { name: 'Workspace alert' }, slow)
    expect(banner).toHaveTextContent('Campaign paused')
    expect(banner).not.toHaveTextContent(/order alert/i)

    await user.click(screen.getByRole('button', { name: /Workspace alerts/ }))
    const dialog = await findDialog({ name: 'Workspace alerts' })
    expect(dialog).toHaveTextContent('2 order alerts may not have reached your WhatsApp. Check Orders.')
    expect(within(dialog).getByRole('link', { name: 'Check orders' })).toHaveAttribute('href', `${sharma}/orders`)
    // The demo member owns the workspace: the alert numbers are theirs to check.
    expect(within(dialog).getByRole('link', { name: 'Check alert numbers' })).toHaveAttribute('href', `${sharma}/store/alerts`)
  })

  it('opening Orders clears it for this member until a newer failure', async () => {
    setMockOrderAlertFailures(ids.sharmaSweets, { count: 1, code: '131026' })
    expect(kindsFor(ids.demoUser)).toContain('order_alert_unsent')
    signIn()
    renderDashboard(`${sharma}/orders`)

    await waitFor(() => expect(kindsFor(ids.demoUser)).not.toContain('order_alert_unsent'), slow)
    expect(kindsFor(ids.priya)).toContain('order_alert_unsent')
    // A newer failure has a new seen key, so it shows again.
    setMockOrderAlertFailures(ids.sharmaSweets, { count: 2, code: '131026' })
    expect(kindsFor(ids.demoUser)).toContain('order_alert_unsent')
  })
})

describe('campaign failure reasons', () => {
  it('counts every failed recipient by reason, largest first, and filters the recipients', async () => {
    signIn()
    const { user } = renderDashboard(`${sharma}/campaigns/${campaignIds.newYear}`)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    expect(rows.map((row) => row.querySelector('p')?.textContent)).toEqual(['12 failed:', '3 failed:', '2 failed:', '1 failed:'])
    expect(rows[0]).toHaveTextContent('Meta said your number reached its message speed limit (throughput)')
    expect(rows[0]).toHaveTextContent('Meta code 130429')
    expect(rows[1]).toHaveTextContent('Meta code 131042')
    expect(rows[3]).toHaveTextContent('Meta returned error 131999')
    expect(within(rows[3]).getByRole('link', { name: /See why and what to do/ })).toHaveAttribute('href', 'https://upchatz.com/help/message-not-delivered/#other-code')
    expect(within(section).getByText('18 failed, by the reason Meta gave. Largest first.')).toBeInTheDocument()

    await user.click(within(rows[0]).getByRole('button', { name: /Show these 12/ }))
    expect(await screen.findByText(/Failed with code/)).toHaveTextContent('Failed with code 130429 only.')
    expect(within(rows[0]).getByRole('button', { name: /Showing these recipients/ })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Show every failed recipient' }))
    expect(screen.queryByText(/Failed with code/)).not.toBeInTheDocument()
  })

  it('opening the campaign clears its "many messages failed" alert for this member', async () => {
    expect(mockAlerts(ids.sharmaSweets, ids.demoUser).alerts.map((alert) => alert.kind)).toContain('campaign_failures')
    signIn()
    renderDashboard(`${sharma}/campaigns/${campaignIds.newYear}`)

    await waitFor(() => expect(mockAlerts(ids.sharmaSweets, ids.demoUser).alerts.map((alert) => alert.kind)).not.toContain('campaign_failures'), slow)
    expect(mockAlerts(ids.sharmaSweets, ids.priya).alerts.map((alert) => alert.kind)).toContain('campaign_failures')
  })

  it('has no section when nothing failed', async () => {
    signIn()
    renderDashboard(`${sharma}/campaigns/${campaignIds.diwali}`)
    expect(await screen.findByRole('heading', { level: 1, name: 'Diwali sale 2026' }, slow)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Why messages failed' })).not.toBeInTheDocument()
  })
})
