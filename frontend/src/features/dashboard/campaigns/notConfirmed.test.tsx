import { render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { CampaignStatsGrid } from './components/CampaignStatsGrid'
import { campaignIds, failureReasons, findCampaign } from './mockState'

const page = `/app/w/${ids.sharmaSweets}/campaigns/${campaignIds.newYear}`
const slow = { timeout: 10_000 }
const COPY = "Not confirmed: Meta didn't confirm this message. It may or may not have arrived. Check before sending again."

/** Three of the New year campaign's failures become Not confirmed: two without an answer, one code 1 on the send. */
function withNotConfirmed() {
  const record = findCampaign(ids.sharmaSweets, campaignIds.newYear)!
  const failed = record.recipients.filter((recipient) => recipient.status === 'failed' && recipient.error_code === '130429')
  failed[0].error_code = 'network_unknown'
  failed[1].error_code = 'network_unknown'
  failed[2].error_code = 'meta_unconfirmed'
  return record
}

describe('Not confirmed campaign recipients', () => {
  it('are counted on their own in the failure reasons', () => {
    const reasons = failureReasons(withNotConfirmed())
    expect(reasons.total_failed).toBe(18)
    expect(reasons.total_unconfirmed).toBe(3)
  })

  it('get their own group, a line under Failed, and the agreed words in the recipients list', async () => {
    withNotConfirmed()
    signIn()
    const { user } = renderDashboard(page)

    const section = (await screen.findByRole('heading', { name: 'Why messages failed' }, slow)).closest('section')!
    const rows = await within(section).findAllByRole('listitem', undefined, slow)
    const group = rows.find((row) => row.textContent?.includes('Not confirmed'))!
    expect(group).toHaveTextContent("Not confirmed: Meta didn't confirm this message")
    expect(group).toHaveTextContent('It may or may not have arrived. Check before sending again.')
    expect(group.querySelector('p')?.textContent).toBe('3 failed:')
    expect(group.querySelector('p.font-mono')).toBeNull() // no "Meta codes network_unknown …" line
    expect(within(group).getByRole('link', { name: /See why and what to do/ })).toHaveAttribute(
      'href',
      'https://upchatz.com/help/message-not-delivered/#not-confirmed',
    )
    // Not folded into another reason: the speed limit group lost exactly these three.
    expect(rows[0]).toHaveTextContent('Meta code 130429')
    expect(rows[0].querySelector('p')?.textContent).toBe('9 failed:')

    const failedTotal = document.querySelector('[data-stat="unconfirmed"]')
    expect(failedTotal).toHaveTextContent('3 not confirmed: may have arrived')

    expect(within(group).getByRole('button', { name: /Show unclear Meta answer \(1\)/ })).toBeInTheDocument()
    await user.click(within(group).getByRole('button', { name: /Show no answer \(2\)/ }))
    expect(await screen.findByText('Not confirmed (no answer) only.')).toBeInTheDocument()
    expect(screen.queryAllByText(/network_unknown/)).toHaveLength(0)
    await waitFor(() => {
      const table = screen.getByRole('table', { name: 'Campaign recipients' })
      expect(within(table).getAllByText('Not confirmed')).toHaveLength(2)
    }, slow)
    const details = await screen.findAllByText((_, element) => element?.tagName === 'SPAN' && Boolean(element.textContent?.startsWith(COPY)), undefined, slow)
    expect(details).toHaveLength(2)
  })
})

describe('the Failed total', () => {
  it('never says more are not confirmed than failed', () => {
    const stats = { total: 10, skipped: 0, queued: 0, sent: 6, delivered: 5, read: 2, failed: 2, replied: 0 }
    const { container, rerender } = render(<CampaignStatsGrid stats={stats} unconfirmed={5} />)
    expect(container.querySelector('[data-stat="unconfirmed"]')).toHaveTextContent('2 not confirmed: may have arrived')

    rerender(<CampaignStatsGrid stats={{ ...stats, failed: 0 }} unconfirmed={5} />)
    expect(container.querySelector('[data-stat="unconfirmed"]')).toBeNull()
  })
})
