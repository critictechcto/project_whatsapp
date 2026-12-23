import { render, screen } from '@testing-library/react'
import { HttpResponse } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { site } from '../../../config/site'
import { server } from '../../../mocks/node'
import { apiUrl, http } from '../../../mocks/utils'
import { publicPlansHandler } from '../lib/publicPlansFixture'
import { FinalCta } from './FinalCta'

afterEach(() => {
  vi.restoreAllMocks()
})

const terms = () => screen.getByTestId('final-cta-terms')
const WITHOUT_NUMBERS = 'Paid trial of Complete · No automatic charge after the trial · Setup help included'

describe('FinalCta', () => {
  it('starts the trial without a price, then shows the trial terms from the prices request', async () => {
    server.use(publicPlansHandler())
    render(<FinalCta />)

    expect(screen.getByRole('link', { name: 'Start your trial' })).toHaveAttribute('href', site.links.signup)
    expect(terms()).toHaveTextContent(WITHOUT_NUMBERS)

    await vi.waitFor(() =>
      expect(terms()).toHaveTextContent('14-day trial of Complete for ₹99 · No automatic charge after the trial'),
    )
    expect(document.body.textContent).not.toMatch(/free trial|no card|card required/i)
  })

  it('keeps the line without numbers when the trial is off sale or the request fails', async () => {
    const requested = vi.fn()
    server.use(publicPlansHandler({}, { trial: null, onRequest: requested }))
    const { unmount } = render(<FinalCta />)
    await vi.waitFor(() => expect(requested).toHaveBeenCalled())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(terms()).toHaveTextContent(WITHOUT_NUMBERS)
    unmount()

    server.use(http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => HttpResponse.error()))
    render(<FinalCta />)
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(terms()).toHaveTextContent(WITHOUT_NUMBERS)
  })
})
