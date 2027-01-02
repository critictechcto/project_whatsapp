import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RoleEnum } from '../../../../api/types'
import { db } from '../../../../mocks/db'
import { server } from '../../../../mocks/node'
import { http } from '../../../../mocks/utils'
import { ids } from '../../../../mocks/seed'
import { findDialog, renderDashboard, signIn } from '../../../../test/render'
import { setMockMetaPaymentIssue } from '../../analytics/mockMetaSpend'
import { campaignIds, campaignRecords, findCampaign } from '../mockState'

const base = `/app/w/${ids.sharmaSweets}/campaigns`
const slow = { timeout: 5000 }

function setRole(role: RoleEnum) {
  const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)
  if (!membership) throw new Error('membership missing from seed')
  membership.role = role
}

function resends() {
  return campaignRecords().filter((record) => record.campaign.resent_from?.id === campaignIds.newYear)
}

// "New year order updates" (completed, utility template) failed for 12 × 130429, 3 × 131042
// (payment), 2 × 131026 (not on WhatsApp) and 1 × 131999.
describe('resend to failed contacts', () => {
  it('previews who is included and left out, then opens the new draft at its review step', async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)

    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    const dialog = await findDialog()
    const counts = await within(dialog).findByRole('group', { name: 'Who the draft includes' }, slow)
    expect(counts).toHaveTextContent('16in the new draft')
    expect(counts).toHaveTextContent('2left out')
    expect(within(dialog).getByText("Sending again won't help")).toBeInTheDocument()
    expect(within(dialog).getByText(/Meta said your number reached its message speed limit/)).toBeInTheDocument()
    // The payment failures are included, with what to fix first and the help link.
    const included = within(dialog).getByRole('region', { name: 'Included' })
    const payment = within(included).getByText(/problem with your payment method/, { selector: 'p' }).closest('li')!
    expect(payment).toHaveTextContent('Fix this first:')
    expect(within(payment).getByRole('link', { name: /See why and what to do/ })).toHaveAttribute(
      'href',
      'https://upchatz.com/help/message-not-delivered/#code-131042',
    )
    expect(within(dialog).queryByText('Fix the payment method at Meta before you send')).not.toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Make a draft for 16 contacts' }))

    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const [draft] = resends()
    expect(router.state.location.pathname).toBe(`${base}/${draft.campaign.id}/edit`)
    expect(await screen.findByRole('heading', { name: 'Review and launch' }, slow)).toBeInTheDocument()
    expect(await screen.findByText('This draft resends a campaign to its failed contacts', {}, slow)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'New year order updates' })).toHaveAttribute('href', `${base}/${campaignIds.newYear}`)
    expect(draft.campaign.status).toBe('draft')
    expect(draft.campaign.audience.contact_ids).toHaveLength(16)
    // The source keeps its own results.
    const source = campaignRecords().find((record) => record.campaign.id === campaignIds.newYear)!
    expect(source.campaign.status).toBe('completed')
    expect(source.recipients.filter((recipient) => recipient.status === 'failed')).toHaveLength(18)
  })

  it('starts from one reason in "Why messages failed"', async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    await user.click(within(rows[0]).getByRole('button', { name: /Resend to these 12/ }))
    const dialog = await findDialog()
    expect(within(dialog).getByRole('heading', { name: 'Resend to these failed contacts' })).toBeInTheDocument()
    await user.click(await within(dialog).findByRole('button', { name: 'Make a draft for 12 contacts' }, slow))

    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const [draft] = resends()
    expect(draft.campaign.resend_error_code).toBe('130429')
    expect(draft.campaign.audience.contact_ids).toHaveLength(12)
  })

  it('opens the same draft on a second try instead of making another', async () => {
    signIn()
    const first = renderDashboard(`${base}/${campaignIds.newYear}`)
    await first.user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    await first.user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 16 contacts' }, slow))
    await waitFor(() => expect(first.router.state.location.search).toBe('?step=review'), slow)
    first.unmount()

    const second = renderDashboard(`${base}/${campaignIds.newYear}`)
    await second.user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    const dialog = await findDialog()
    expect(await within(dialog).findByText('You already made this draft', {}, slow)).toBeInTheDocument()
    await second.user.click(within(dialog).getByRole('button', { name: 'Open the draft' }))

    await waitFor(() => expect(second.router.state.location.search).toBe('?step=review'), slow)
    expect(resends()).toHaveLength(1)
    expect(second.router.state.location.pathname).toBe(`${base}/${resends()[0].campaign.id}/edit`)
  })

  it('warns strongly while Meta still has a payment problem, in the dialog and at review', async () => {
    setMockMetaPaymentIssue(ids.sharmaSweets, 3)
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)

    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    const dialog = await findDialog()
    expect(await within(dialog).findByText('Fix the payment method at Meta before you send', {}, slow)).toBeInTheDocument()
    await user.click(await within(dialog).findByRole('button', { name: 'Make a draft for 16 contacts' }, slow))

    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const warning = (await screen.findByText('Fix the payment method at Meta before you send', {}, slow)).closest('[role="alert"]')!
    expect(warning).toHaveTextContent('these messages fail again if you launch now')
  })

  it('offers no resend for reasons where it cannot help, and says when 131049 can be resent', async () => {
    const record = findCampaign(ids.sharmaSweets, campaignIds.newYear)!
    record.campaign.completed_at = new Date(Date.now() - 3_600_000).toISOString()
    for (const recipient of record.recipients) if (recipient.error_code === '131999') recipient.error_code = '131049'
    signIn()
    renderDashboard(`${base}/${campaignIds.newYear}`)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    const notOnWhatsApp = rows.find((row) => row.textContent?.includes('Meta code 131026'))!
    expect(within(notOnWhatsApp).getByRole('button', { name: /Show these 2/ })).toBeInTheDocument()
    expect(within(notOnWhatsApp).queryByRole('button', { name: /Resend/ })).not.toBeInTheDocument()
    const heldBack = rows.find((row) => row.textContent?.includes('Meta code 131049'))!
    expect(within(heldBack).queryByRole('button', { name: /Resend/ })).not.toBeInTheDocument()
    expect(within(heldBack).getByText(/^Can be resent from /)).toBeInTheDocument()
    expect(within(rows[0]).getByRole('button', { name: /Resend to these 12/ })).toBeInTheDocument()
  })

  it('opens the open resend draft of a reason instead of making another', async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)
    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    await user.click(within(rows[0]).getByRole('button', { name: /Resend to these 12/ }))
    await user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 12 contacts' }, slow))
    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const draftId = resends()[0].campaign.id

    await router.navigate(`${base}/${campaignIds.newYear}`)
    const again = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const first = (await within(again).findAllByRole('listitem', undefined, slow))[0]
    expect(await within(first).findByRole('link', { name: /Open the resend draft/ }, slow)).toHaveAttribute(
      'href',
      `${base}/${draftId}/edit?step=review`,
    )
    expect(within(first).queryByRole('button', { name: /Resend to these/ })).not.toBeInTheDocument()
  })

  it("says plainly when the campaign's number is no longer connected", async () => {
    server.use(
      http.get('/api/v1/campaigns/{id}/resend-failed/preview/', ({ params, response }) =>
        response(200).json({
          campaign_id: params.id,
          root_campaign_id: params.id,
          error_code: null,
          failed: 18,
          included: 16,
          left_out: 2,
          include: [{ error_code: '130429', count: 16, fix: '' }],
          leave_out: [{ reason: 'cannot_help', error_code: '131026', count: 2, available_at: null }],
          template_problem: '',
          header_file_missing: false,
          number_disconnected: true,
          existing_draft_id: null,
        }),
      ),
    )
    signIn()
    const { user } = renderDashboard(`${base}/${campaignIds.newYear}`)

    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    const dialog = await findDialog()
    expect(await within(dialog).findByText("This campaign's number is no longer connected", {}, slow)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Make a draft for 16 contacts' })).toBeDisabled()
  })

  it('links every reason to the draft for every failed contact', async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)
    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    await user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 16 contacts' }, slow))
    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const draftId = resends()[0].campaign.id

    await router.navigate(`${base}/${campaignIds.newYear}`)
    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const first = (await within(section).findAllByRole('listitem', undefined, slow))[0]
    expect(await within(first).findByRole('link', { name: /Open the resend draft/ }, slow)).toHaveAttribute(
      'href',
      `${base}/${draftId}/edit?step=review`,
    )
  })

  it('links only the reasons the draft for every failed contact can hold', async () => {
    const record = findCampaign(ids.sharmaSweets, campaignIds.newYear)!
    record.campaign.completed_at = new Date(Date.now() - 3_600_000).toISOString()
    for (const recipient of record.recipients) if (recipient.error_code === '131999') recipient.error_code = '131049'
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)
    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    await user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 15 contacts' }, slow))
    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)

    await router.navigate(`${base}/${campaignIds.newYear}`)
    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    const row = (code: string) => rows.find((item) => item.textContent?.includes(`Meta code ${code}`))!
    expect(await within(row('130429')).findByRole('link', { name: /Open the resend draft/ }, slow)).toBeInTheDocument()
    expect(within(row('131026')).queryByRole('link', { name: /Open the resend draft/ })).not.toBeInTheDocument()
    expect(within(row('131026')).queryByRole('button', { name: /Resend/ })).not.toBeInTheDocument()
    expect(within(row('131049')).queryByRole('link', { name: /Open the resend draft/ })).not.toBeInTheDocument()
    expect(within(row('131049')).getByText(/^Can be resent from /)).toBeInTheDocument()
  })

  it('keeps "Open the draft" working when the number is disconnected', async () => {
    signIn()
    const first = renderDashboard(`${base}/${campaignIds.newYear}`)
    await first.user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    await first.user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 16 contacts' }, slow))
    await waitFor(() => expect(first.router.state.location.search).toBe('?step=review'), slow)
    first.unmount()
    const draftId = resends()[0].campaign.id
    server.use(
      http.get('/api/v1/campaigns/{id}/resend-failed/preview/', ({ params, response }) =>
        response(200).json({
          campaign_id: params.id,
          root_campaign_id: params.id,
          error_code: null,
          failed: 18,
          included: 16,
          left_out: 2,
          include: [{ error_code: '130429', count: 16, fix: '' }],
          leave_out: [],
          template_problem: '',
          header_file_missing: false,
          number_disconnected: true,
          existing_draft_id: draftId,
        }),
      ),
    )

    const second = renderDashboard(`${base}/${campaignIds.newYear}`)
    await second.user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    const dialog = await findDialog()
    expect(await within(dialog).findByRole('button', { name: 'Open the draft' }, slow)).toBeEnabled()
  })

  it('shows the payment warning for a resend of one reason too', async () => {
    setMockMetaPaymentIssue(ids.sharmaSweets, 3)
    signIn()
    const { user } = renderDashboard(`${base}/${campaignIds.newYear}`)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    await user.click(within(rows[0]).getByRole('button', { name: /Resend to these 12/ }))
    const dialog = await findDialog()
    expect(await within(dialog).findByText('Fix the payment method at Meta before you send', {}, slow)).toBeInTheDocument()
  })

  it("keeps a resend draft's template and audience fixed in the wizard", async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/${campaignIds.newYear}`)
    await user.click(await screen.findByRole('button', { name: 'Resend to failed contacts' }, slow))
    await user.click(await within(await findDialog()).findByRole('button', { name: 'Make a draft for 16 contacts' }, slow))
    await waitFor(() => expect(router.state.location.search).toBe('?step=review'), slow)
    const draftId = resends()[0].campaign.id

    await router.navigate(`${base}/${draftId}/edit?step=template`)
    expect(await screen.findByText('Fixed for this resend', {}, slow)).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: /^Template/ })).not.toBeInTheDocument()
    expect(screen.getByLabelText(/^Campaign name/)).toHaveValue('Resend: New year order updates')

    await router.navigate(`${base}/${draftId}/edit?step=audience`)
    expect(await screen.findByText(/16 chosen contacts who didn/, {}, slow)).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: /^Tags/ })).not.toBeInTheDocument()
  })

  it('says how many contacts a launched resend left out', async () => {
    const record = findCampaign(ids.sharmaSweets, campaignIds.newYear)!
    record.campaign.resent_from = { id: campaignIds.orderShipped, name: 'Order shipped update' }
    record.campaign.resend_dropped = { total: 3, reasons: [{ reason: 'no_longer_failed', count: 2 }, { reason: 'opted_out', count: 1 }] }
    signIn()
    renderDashboard(`${base}/${campaignIds.newYear}`)

    expect(await screen.findByText(/^3 contacts were left out because they no longer qualify/, {}, slow)).toBeInTheDocument()
    expect(screen.getByText(/^Got it or still in progress \(2\) · Opted out \(1\)/)).toBeInTheDocument()
    expect(screen.queryByText(/Nobody was left to send it to/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Order shipped update' })).toHaveAttribute('href', `${base}/${campaignIds.orderShipped}`)
  })

  it('says when a scheduled resend was cancelled because nobody was left', async () => {
    const record = findCampaign(ids.sharmaSweets, campaignIds.newYear)!
    record.campaign.status = 'cancelled'
    record.campaign.resent_from = { id: campaignIds.orderShipped, name: 'Order shipped update' }
    record.campaign.resend_dropped = { total: 2, reasons: [{ reason: 'already_resent', count: 2 }] }
    record.recipients = []
    record.campaign.stats = { total: 0, skipped: 0, queued: 0, sent: 0, delivered: 0, read: 0, failed: 0, replied: 0 }
    signIn()
    renderDashboard(`${base}/${campaignIds.newYear}`)

    expect(await screen.findByText(/^2 contacts were left out/, {}, slow)).toBeInTheDocument()
    expect(screen.getByText(/Nobody was left to send it to when it was due/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resend to failed contacts' })).not.toBeInTheDocument()
  })

  it.each<RoleEnum>(['agent', 'viewer'])('is not offered to a %s', async (role) => {
    setRole(role)
    signIn()
    renderDashboard(`${base}/${campaignIds.newYear}`)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    await within(section).findAllByRole('listitem', undefined, slow)
    expect(screen.queryByRole('button', { name: 'Resend to failed contacts' })).not.toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: /Resend to these/ })).not.toBeInTheDocument()
  })

  it('is not offered while a campaign is still sending', async () => {
    signIn()
    renderDashboard(`${base}/${campaignIds.weekendCombo}`)

    expect(await screen.findByRole('heading', { level: 1, name: 'Weekend combo offer' }, slow)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resend to failed contacts' })).not.toBeInTheDocument()
  })
})
