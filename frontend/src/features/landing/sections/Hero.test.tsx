import { act, render, screen, within } from '@testing-library/react'
import { HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { site, trustBadgesFor } from '../../../config/site'
import { server } from '../../../mocks/node'
import { apiUrl, http } from '../../../mocks/utils'
import { fixtureTrial, publicPlansBody, publicPlansHandler } from '../lib/publicPlansFixture'
import { Hero } from './Hero'

const trialLine = () => screen.getByTestId('hero-trial-line')
const WITHOUT_NUMBERS = 'A paid trial of Complete, then a lower first month'

describe('Hero', () => {
  it('shows the trust line under the call to action', () => {
    render(<Hero />)
    const list = screen.getByRole('list', { name: 'Why businesses trust it' })
    const items = within(list)
      .getAllByRole('listitem')
      .map((item) => item.textContent)
    expect(items).toEqual([...trustBadgesFor(site.isMetaTechProvider), 'You own your WhatsApp Business Account'])
    expect(items).toContain('Official WhatsApp Business API')
    expect(items).toContain('0% markup on Meta’s message fees')
  })

  it('names the Tech Provider status only while it is switched on', () => {
    expect(trustBadgesFor(true)).toEqual([
      'Official WhatsApp Business API',
      'Meta Tech Provider',
      '0% markup on Meta’s message fees',
    ])
    expect(trustBadgesFor(false)).toEqual(['Official WhatsApp Business API', '0% markup on Meta’s message fees'])
  })

  it('never claims Meta approval, partnership or endorsement', () => {
    const { container } = render(<Hero />)
    expect(container.textContent).not.toMatch(/meta[- ]approved|approved by meta|meta partner|certified by meta|endorsed by meta/i)
  })
})

describe('Hero: the trial line under the button', () => {
  function expectNeverFree() {
    expect(document.body.textContent).not.toMatch(/free trial|\d+[- ]day free|no card|card (is )?(not )?required/i)
  }

  it('says what the trial costs and the first-month discount once the prices arrive', async () => {
    server.use(publicPlansHandler())
    render(<Hero />)

    // First render (and the prerendered page): the same promise with no numbers.
    expect(screen.getByRole('link', { name: /Start your trial/ })).toHaveAttribute('href', site.links.signup)
    expect(trialLine()).toHaveTextContent(WITHOUT_NUMBERS)
    expectNeverFree()

    await vi.waitFor(() => expect(trialLine()).toHaveTextContent('14-day trial of Complete for ₹99, then 50% off your first month'))
    expectNeverFree()
  })

  it('follows the trial settings and adds "plus GST" only when GST is charged', async () => {
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () =>
        HttpResponse.json({
          ...publicPlansBody({}, undefined, { ...fixtureTrial, price_paise: 149_00, days: 7, first_month_discount_percent: 30 }),
          gst_rate_percent: 18,
        }),
      ),
    )
    render(<Hero />)
    await vi.waitFor(() =>
      expect(trialLine()).toHaveTextContent('7-day trial of Complete for ₹149 plus GST, then 30% off your first month'),
    )
  })

  it('keeps the line without numbers when the trial is off sale', async () => {
    const requested = vi.fn()
    server.use(publicPlansHandler({}, { trial: null, onRequest: requested }))
    render(<Hero />)
    await vi.waitFor(() => expect(requested).toHaveBeenCalled())
    await act(async () => {})
    expect(trialLine()).toHaveTextContent(WITHOUT_NUMBERS)
    expectNeverFree()
  })

  it('keeps the line without numbers when the request fails', async () => {
    const requested = vi.fn()
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => {
        requested()
        return HttpResponse.error()
      }),
    )
    render(<Hero />)
    await vi.waitFor(() => expect(requested).toHaveBeenCalled())
    await act(async () => {})
    expect(trialLine()).toHaveTextContent(WITHOUT_NUMBERS)
    expect(trialLine().textContent).not.toMatch(/₹|\d+%|\d+-day/)
  })
})
