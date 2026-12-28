import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { inboxMockIds } from './mockData'

describe('composer on touch screens', () => {
  it('gives the reply and note toggle a 44 px hit area', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/inbox/${inboxMockIds.meera}`)

    const mode = await screen.findByRole('group', { name: 'Composer mode' }, { timeout: 10_000 })
    for (const button of within(mode).getAllByRole('button')) expect(button).toHaveClass('touch-target')
  })
})
