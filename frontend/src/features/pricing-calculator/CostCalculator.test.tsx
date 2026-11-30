import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { server } from '../../mocks/node'
import { apiUrl, http } from '../../mocks/utils'
import { publicPlansHandler } from '../landing/lib/publicPlansFixture'
import { CostCalculator } from './CostCalculator'

afterEach(() => {
  vi.unstubAllEnvs()
})

const total = () => screen.getByTestId('cost-total').textContent
const typicalTotal = () => screen.getByTestId('cost-typical-total').textContent

async function renderReady() {
  server.use(publicPlansHandler())
  render(<CostCalculator />)
  await screen.findByTestId('cost-total')
}

describe('Cost calculator', () => {
  it('shows a calm placeholder first, then the estimate for Complete', async () => {
    server.use(publicPlansHandler())
    render(<CostCalculator />)

    // The prerendered page and the first client render: no numbers yet.
    expect(screen.getByTestId('cost-estimate-placeholder')).toHaveTextContent('Loading current plan prices')
    expect(screen.queryByTestId('cost-total')).not.toBeInTheDocument()

    await screen.findByTestId('cost-total')
    expect(screen.queryByTestId('cost-estimate-placeholder')).not.toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: 'Plan' })).getByRole('button', { name: 'Complete' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    // Complete includes 2 numbers, so 1,500 service replies are inside the 2,000 free.
    expect(screen.getByLabelText('WhatsApp numbers')).toHaveValue('2')
    // ₹1,999 plan + ₹1,726 marketing + ₹115 utility.
    expect(total()).toBe('₹3,840')
    // Average typical plan ₹2,150 + Meta with a 20% markup (₹2,209) + ₹2,500 store add-on.
    expect(typicalTotal()).toBe('₹6,859')
    expect(screen.getByLabelText('Plan price, per month')).toHaveValue('2150')
    expect(screen.getByRole('columnheader', { name: 'Typical provider (average)' })).toBeInTheDocument()
    expect(screen.getByText('You save about ₹3,019 a month')).toBeInTheDocument()
    expect(screen.getByText(/₹36,228 a year, 44% less than a typical provider on average/)).toBeInTheDocument()
    expect(screen.getByText(/Meta’s rates for India as of 1 October 2026/)).toBeInTheDocument()
    expect(screen.getByText(/Estimate, before GST/)).toBeInTheDocument()
  })

  it('updates the totals as message counts change, in Indian digit grouping', async () => {
    const user = userEvent.setup()
    await renderReady()

    const marketing = screen.getByLabelText('Marketing messages')
    await user.clear(marketing)
    await user.type(marketing, '1,00,000')
    expect(marketing).toHaveValue('100000')
    // 1,00,000 × ₹0.8631 = ₹86,310, plus ₹115 utility and the ₹1,999 plan.
    expect(total()).toBe('₹88,424')

    const service = screen.getByLabelText('Service replies')
    await user.clear(service)
    await user.type(service, '2600')
    // 600 replies above 2 × 1,000 free, at ₹0.115.
    expect(total()).toBe('₹88,493')
  })

  it('drops the store add-on for Marketer and shows a neutral line when nothing is saved', async () => {
    const user = userEvent.setup()
    await renderReady()
    expect(screen.getByLabelText('Store or chatbot add-on, per month')).toHaveValue('2500')

    await user.click(screen.getByRole('button', { name: 'Marketer' }))
    expect(screen.queryByLabelText('Store or chatbot add-on, per month')).not.toBeInTheDocument()
    expect(screen.getByLabelText('WhatsApp numbers')).toHaveValue('1')

    // Typical provider at the same plan price and no markup: the two totals match.
    fireEvent.change(screen.getByLabelText('Plan price, per month'), { target: { value: '999' } })
    fireEvent.change(screen.getByLabelText('Markup on Meta’s rates'), { target: { value: '0' } })
    expect(total()).toBe(typicalTotal())
    expect(screen.getByText('With these assumptions the two totals are the same.')).toBeInTheDocument()
    expect(screen.queryByText(/You save about/)).not.toBeInTheDocument()
  })

  it('uses the annual price per month and lists what the plan includes', async () => {
    const user = userEvent.setup()
    await renderReady()

    await user.click(screen.getByRole('button', { name: 'Annual' }))
    // ₹19,190 a year is ₹1,599 a month.
    expect(total()).toBe('₹3,440')

    const included = screen.getByRole('table', { name: /Included with the UpChatz Complete plan/ })
    expect(within(included).getByText('0% markup on Meta’s message charges')).toBeInTheDocument()
    expect(within(included).getByText('Campaigns and keyword automations')).toBeInTheDocument()
    expect(within(included).getByText('Bookings with advance payment')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Marketer' }))
    const marketer = screen.getByRole('table', { name: /Included with the UpChatz Marketer plan/ })
    expect(within(marketer).queryByText('Bookings with advance payment')).not.toBeInTheDocument()
  })

  it('keeps the checklist and the line-by-line charges behind disclosures on phones', async () => {
    const user = userEvent.setup()
    await renderReady()

    const toggle = screen.getByRole('button', { name: 'Meta’s charges, line by line' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    const panel = document.getElementById(toggle.getAttribute('aria-controls')!)!
    expect(panel).toHaveClass('max-md:hidden')
    expect(panel).toHaveTextContent('Marketing messages: 2,000 × ₹0.8631')
    await user.click(toggle)
    expect(panel).not.toHaveClass('max-md:hidden')
  })

  it('says why when prices cannot be loaded', async () => {
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () =>
        HttpResponse.json({ error: { code: 'upstream_unavailable', message: 'Down', details: null } }, { status: 503 }),
      ),
    )
    render(<CostCalculator />)
    expect(await screen.findByText('The estimate needs current plan prices and Meta’s rates.')).toBeInTheDocument()
  })

  it('stays on the placeholder when the response has no Meta rates', async () => {
    server.use(publicPlansHandler({}, { metaRates: null }))
    render(<CostCalculator />)
    await vi.waitFor(() => expect(screen.getByTestId('cost-estimate-placeholder')).toBeInTheDocument())
    expect(screen.queryByTestId('cost-total')).not.toBeInTheDocument()
  })

  it('shows the placeholder in mock builds without a prices origin', () => {
    vi.stubEnv('VITE_PRICING_API_URL', '')
    vi.stubEnv('VITE_API_MODE', 'mock')
    render(<CostCalculator />)
    expect(screen.getByTestId('cost-estimate-placeholder')).toHaveTextContent('couldn’t be loaded here')
  })
})
