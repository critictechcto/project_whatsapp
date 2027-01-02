import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids, seedWaba } from '../../../../mocks/seed'
import { renderDashboard, signIn } from '../../../../test/render'
import { campaignIds, findCampaign } from '../../campaigns/mockState'
import { whatsappState } from '../mockState'
import { audienceExceedsRoom, portfolioForNumber, type MessagingLimitPortfolio } from './api'
import { freesUpSentence, limitHeadline, usedShare } from './copy'

const PORTFOLIO = seedWaba.business_id
const whatsapp = `/app/w/${ids.sharmaSweets}/whatsapp`

function portfolio(overrides: Partial<MessagingLimitPortfolio> = {}): MessagingLimitPortfolio {
  return {
    key: PORTFOLIO,
    business_id: PORTFOLIO,
    limit_tier: 'TIER_250',
    limit: 250,
    limit_state: 'known',
    used: 70,
    remaining: 180,
    level: 'ok',
    limit_synced_at: null,
    next_frees_up_at: null,
    frees_up: [],
    numbers: [{ id: ids.phoneMain, display_phone_number: '+91 98290 11223', verified_name: 'Sharma Sweets' }],
    ...overrides,
  }
}

function setTier(tier: string) {
  for (const number of whatsappState().numbers) number.messaging_limit_tier = tier
}

async function limitSection() {
  return within(await screen.findByRole('region', { name: 'Meta sending limit' }))
}

describe('messaging limit copy', () => {
  it('words each state', () => {
    expect(limitHeadline(portfolio())).toBe('About 180 of 250 customers left')
    expect(limitHeadline(portfolio({ level: 'unlimited', limit: null, remaining: null, limit_state: 'unlimited' }))).toBe(
      'No daily limit from Meta',
    )
    expect(limitHeadline(portfolio({ level: 'unknown', limit: null, remaining: null, limit_state: 'unknown' }))).toBe('Limit not known yet')
    expect(limitHeadline(portfolio({ limit: 100000, remaining: 99000, used: 1000 }))).toBe('About 99,000 of 1,00,000 customers left')
  })

  it('caps the bar at the limit', () => {
    expect(usedShare(portfolio({ used: 300, remaining: 0, level: 'used_up' }))).toBe(1)
    expect(usedShare(portfolio({ limit: null, remaining: null, level: 'unknown' }))).toBeNull()
  })

  it('says room comes back gradually, not at midnight', () => {
    const now = Date.parse('2026-12-31T06:00:00Z')
    const text = freesUpSentence(
      portfolio({
        next_frees_up_at: '2026-12-31T06:40:00Z',
        frees_up: [
          { until: '2026-12-31T07:00:00Z', count: 4 },
          { until: '2026-12-31T09:00:00Z', count: 6 },
          { until: '2026-12-31T20:00:00Z', count: 60 },
        ],
      }),
      'Asia/Kolkata',
      now,
    )
    expect(text).toContain('24 hours after each customer was messaged, not at midnight')
    expect(text).toContain('12:10 PM')
    expect(text).toContain('About 10 free up in the next 3 hours')
    expect(text).not.toContain('tomorrow')
  })

  it('says tomorrow when the next room comes back after midnight in the workspace time zone', () => {
    // 10:30 PM in India; the next customer frees up at 12:30 AM there.
    const now = Date.parse('2026-12-31T17:00:00Z')
    const text = freesUpSentence(portfolio({ next_frees_up_at: '2026-12-31T19:00:00Z' }), 'Asia/Kolkata', now)
    expect(text).toContain('The next one frees up at 12:30 AM tomorrow.')
  })

  it('warns only when a known limit has less room than the audience', () => {
    expect(audienceExceedsRoom(portfolio({ remaining: 10 }), 11)).toBe(true)
    expect(audienceExceedsRoom(portfolio({ remaining: 10 }), 10)).toBe(false)
    expect(audienceExceedsRoom(portfolio({ level: 'unlimited', remaining: null }), 5000)).toBe(false)
    expect(audienceExceedsRoom(portfolio({ level: 'unknown', remaining: null }), 5000)).toBe(false)
    expect(audienceExceedsRoom(undefined, 5000)).toBe(false)
  })

  it('finds the portfolio of a sending number', () => {
    const limits = { generated_at: '2026-12-31T06:00:00Z', portfolios: [portfolio()] }
    expect(portfolioForNumber(limits, ids.phoneMain)?.key).toBe(PORTFOLIO)
    expect(portfolioForNumber(limits, 'another')).toBeUndefined()
  })
})

describe('messaging limit on the WhatsApp page', () => {
  it('shows a nearly used limit with a bar and the honest caveats', async () => {
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText('About 9 of 2,000 customers left')).toBeInTheDocument()
    expect(section.getByRole('meter')).toHaveAttribute('aria-valuenow', '1991')
    expect(section.getByText(/^Nearly used/)).toBeInTheDocument()
    expect(section.getByText(/not at midnight/)).toBeInTheDocument()
    expect(section.getByText('Limit set by Meta')).toBeInTheDocument()
    expect(section.getByText(/from another app, tool or account/)).toBeInTheDocument()
    expect(section.getByText(/Replies inside the 24-hour customer service window don’t use the limit/)).toBeInTheDocument()
    expect(section.getByText(/separate from error 131049/)).toBeInTheDocument()
    expect(section.getByRole('link', { name: /How many customers can I message in a day/ })).toHaveAttribute(
      'href',
      'https://upchatz.com/help/messaging-limit/',
    )
  })

  it('shows plenty of room', async () => {
    setTier('TIER_250')
    whatsappState().limitUsed[PORTFOLIO] = 70
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText('About 180 of 250 customers left')).toBeInTheDocument()
    expect(section.queryByText(/^Nearly used/)).not.toBeInTheDocument()
  })

  it('shows a used-up limit', async () => {
    setTier('TIER_250')
    whatsappState().limitUsed[PORTFOLIO] = 260
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText('About 0 of 250 customers left')).toBeInTheDocument()
    expect(section.getByText(/Used up for now/)).toBeInTheDocument()
  })

  it('shows an unlimited portfolio', async () => {
    setTier('TIER_UNLIMITED')
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText('No daily limit from Meta')).toBeInTheDocument()
    expect(section.queryByRole('meter')).not.toBeInTheDocument()
  })

  it('shows an unknown limit', async () => {
    setTier('TIER_NOT_SET')
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText('Limit not known yet')).toBeInTheDocument()
    expect(section.getByText(/Meta hasn't told us this account's limit yet/)).toBeInTheDocument()
    expect(section.getByText(/About 37 customers messaged/)).toBeInTheDocument()
    expect(screen.getAllByText('Not known yet').length).toBeGreaterThan(0) // the numbers table
  })

  it('counts an account without a portfolio id on its own', async () => {
    whatsappState().accounts[0].business_id = ''
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText(/didn't share which business portfolio/)).toBeInTheDocument()
  })

  it('asks to connect a number when none is connected', async () => {
    whatsappState().accounts[0].status = 'disconnected'
    signIn()
    renderDashboard(whatsapp)
    const section = await limitSection()

    expect(await section.findByText(/Connect a WhatsApp number to see how many customers/)).toBeInTheDocument()
  })
})

describe('messaging limit elsewhere', () => {
  it('replaces the per-number tier on Home', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}`)
    const section = await screen.findByRole('region', { name: 'Meta sending limit' })

    expect(await within(section).findByText('About 9 of 2,000 customers left')).toBeInTheDocument()
    expect(screen.queryByText(/Messaging limit: up to/)).not.toBeInTheDocument()
  })

  it('warns on the review step when the audience is bigger than the room left, without blocking', async () => {
    signIn()
    const { user, router } = renderDashboard(`/app/w/${ids.sharmaSweets}/campaigns/${campaignIds.navratri}/edit?step=review`)

    expect(await screen.findByText('This audience may be bigger than your sending limit')).toBeInTheDocument()
    expect(screen.getByText(/goes to 13 customers, and about 9 more can get a message/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Schedule it for later' })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: 'Choose a smaller audience' }))
    await waitFor(() => expect(router.state.location.search).toBe('?step=audience'))
  })

  it('stays quiet when the audience fits', async () => {
    whatsappState().limitUsed[PORTFOLIO] = 10
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/campaigns/${campaignIds.navratri}/edit?step=review`)

    expect(await screen.findByText('About 1,990 of 2,000 customers left')).toBeInTheDocument()
    expect(screen.queryByText('This audience may be bigger than your sending limit')).not.toBeInTheDocument()
  })

  it('explains a campaign paused by a Meta restriction and links the help', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/campaigns/${campaignIds.weekendCombo}`)

    expect(await screen.findByText('Paused because of a problem Meta reported')).toBeInTheDocument()
    // The reason shows in the paused notice and again elsewhere on the page.
    expect(
      screen.getAllByText(/Meta limited sending from this number \(error 131048\)/).length,
    ).toBeGreaterThan(0)
    expect(screen.getByText(/Customers already tried are not sent again/)).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: /See why and what to do about .*131048/ })
    expect(links[0]).toHaveAttribute('href', 'https://upchatz.com/help/failed-account-or-payment/#code-131048')
    expect(screen.getByRole('button', { name: 'Resume' })).toBeInTheDocument()
  })

  it.each([
    ['133010', "Meta says this number isn't registered on WhatsApp any more (error 133010)."],
    ['131045', "Meta couldn't send from this number because of a problem with its registration (error 131045)."],
    ['131037', "Meta hasn't approved the display name of this test number, so it can't send yet (error 131037)."],
    ['131057', 'Meta is doing maintenance on this WhatsApp Business Account, for example raising its sending speed (error 131057).'],
  ])('uses the same title for a campaign paused for error %s', async (code, what) => {
    const record = findCampaign(ids.sharmaSweets, campaignIds.weekendCombo)!
    record.campaign.last_error_code = code
    record.campaign.last_error = `${what} UpChatz paused the campaign so the customers not sent yet aren't missed. Then resume the campaign.`
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/campaigns/${campaignIds.weekendCombo}`)

    expect(await screen.findByText('Paused because of a problem Meta reported')).toBeInTheDocument()
    expect(screen.queryByText('Paused because Meta restricted sending')).not.toBeInTheDocument()
    expect(screen.getByText(/Customers already tried are not sent again/)).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: new RegExp(`See why and what to do about .*${code}`) })
    const anchor = code === '131045' ? 'code-133010' : `code-${code}`
    const page = code === '131057' ? 'failed-meta-problem' : 'failed-account-or-payment'
    expect(links[0]).toHaveAttribute('href', `https://upchatz.com/help/${page}/#${anchor}`)
  })
})
