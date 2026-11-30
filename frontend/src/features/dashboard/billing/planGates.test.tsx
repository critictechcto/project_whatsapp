import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { setMockPlan } from './mocks'

const ws = `/app/w/${ids.sharmaSweets}`
const slow = { timeout: 20_000 }

describe('plan gates', () => {
  it('shows a campaigns upgrade panel on Seller and keeps the nav item', async () => {
    setMockPlan(ids.sharmaSweets, 'seller')
    signIn()
    renderDashboard(`${ws}/campaigns`)
    expect(await screen.findByRole('heading', { name: "Campaigns aren't included in your plan" }, slow)).toBeInTheDocument()
    expect(await screen.findByText('Included in Marketer and Complete.', undefined, slow)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Compare plans' })).toHaveAttribute('href', `${ws}/billing/plans`)
    expect(screen.getAllByRole('link', { name: /Campaigns/ }).length).toBeGreaterThan(0)
  })

  it('shows a catalog upgrade panel on Marketer', async () => {
    setMockPlan(ids.sharmaSweets, 'marketer')
    signIn()
    renderDashboard(`${ws}/catalog`)
    expect(await screen.findByRole('heading', { name: "Selling on WhatsApp isn't included in your plan" }, slow)).toBeInTheDocument()
    expect(await screen.findByText('Included in Seller and Complete.', undefined, slow)).toBeInTheDocument()
  })

  it('gates orders on Marketer too', async () => {
    setMockPlan(ids.sharmaSweets, 'marketer')
    signIn()
    renderDashboard(`${ws}/orders`)
    expect(await screen.findByRole('heading', { name: "Selling on WhatsApp isn't included in your plan" }, slow)).toBeInTheDocument()
  })

  it('opens campaigns on Complete', async () => {
    signIn()
    renderDashboard(`${ws}/campaigns`)
    expect(await screen.findByRole('heading', { level: 1, name: 'Campaigns' }, slow)).toBeInTheDocument()
    expect(screen.queryByText("Campaigns aren't included in your plan")).not.toBeInTheDocument()
  })
})
