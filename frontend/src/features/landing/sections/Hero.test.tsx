import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { site, trustBadgesFor } from '../../../config/site'
import { Hero } from './Hero'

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
