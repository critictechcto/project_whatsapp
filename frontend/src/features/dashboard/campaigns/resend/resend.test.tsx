import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RoleEnum } from '../../../../api/types'
import { db } from '../../../../mocks/db'
import { ids } from '../../../../mocks/seed'
import { findDialog, renderDashboard, signIn } from '../../../../test/render'
import { setMockMetaPaymentIssue } from '../../analytics/mockMetaSpend'
import { campaignIds, campaignRecords } from '../mockState'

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
    const payment = within(included).getByText(/problem with your payment method/).closest('li')!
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
