import { screen, waitFor } from '@testing-library/react'
import { HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { server } from '../../../mocks/node'
import { apiUrl, http } from '../../../mocks/utils'
import { renderDashboard } from '../../../test/render'
import { setMockTrialSettings } from '../billing/mocks'

const terms = () => screen.getByTestId('register-trial-terms')
const PUBLIC_PLANS_KEY = ['public', 'billing', 'public-plans']
const NEVER_FREE = /free trial|\d+[- ]day free|no card|card (is )?(not )?required/i

describe('sign-up page: what the trial costs', () => {
  it('says nothing is charged at sign-up and states the trial price from the public plans', async () => {
    renderDashboard('/app/register')
    await screen.findByRole('heading', { name: 'Create your account' })
    expect(terms()).toHaveTextContent(/^Nothing is charged when you sign up\./)

    await waitFor(() =>
      expect(terms()).toHaveTextContent(
        'Nothing is charged when you sign up. When you’re ready to send messages, start a 14-day trial of the Complete plan for ₹99: one payment, with no automatic charge after it.',
      ),
    )
    expect(document.body.textContent).not.toMatch(NEVER_FREE)
  })

  it('follows the trial settings', async () => {
    setMockTrialSettings({ pricePaise: 149_50, days: 7 })
    renderDashboard('/app/register')
    await waitFor(() => expect(terms()).toHaveTextContent('start a 7-day trial of the Complete plan for ₹149.50:'))
  })

  it('reads without numbers while the trial is off sale or the request fails', async () => {
    setMockTrialSettings({ onSale: false })
    const { unmount, queryClient } = renderDashboard('/app/register')
    await waitFor(() => expect(queryClient.getQueryState(PUBLIC_PLANS_KEY)?.status).toBe('success'))
    expect(terms()).toHaveTextContent(
      'Nothing is charged when you sign up. When you’re ready to send messages, start a paid trial of the Complete plan: one payment, with no automatic charge after it.',
    )
    unmount()

    const requested = vi.fn()
    server.use(
      http.untyped.get(apiUrl('/api/v1/billing/public-plans/'), () => {
        requested()
        return HttpResponse.json({ error: { code: 'upstream_unavailable', message: 'Down', details: null } }, { status: 503 })
      }),
    )
    const failed = renderDashboard('/app/register')
    await waitFor(() => expect(failed.queryClient.getQueryState(PUBLIC_PLANS_KEY)?.status).toBe('error'))
    expect(requested).toHaveBeenCalled()
    expect(terms()).toHaveTextContent('start a paid trial of the Complete plan: one payment')
    expect(terms().textContent).not.toMatch(/₹|\d+-day/)
  })

  it('shows no trial terms to someone joining a workspace by invitation', async () => {
    renderDashboard(`/app/register?next=${encodeURIComponent('/app/invitations/accept?token=abc')}`)
    expect(await screen.findByText('Use the email address your invitation was sent to.')).toBeInTheDocument()
    expect(screen.queryByTestId('register-trial-terms')).not.toBeInTheDocument()
  })
})
