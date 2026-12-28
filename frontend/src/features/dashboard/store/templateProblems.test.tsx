import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids, seedTemplates } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { storeState } from './mockState'
import { storeTemplateProblem } from './templateProblem'

const storePath = `/app/w/${ids.sharmaSweets}/store`
const lazy = { timeout: 10_000 }
const body = (variables: number) => ({ type: 'BODY', text: Array.from({ length: variables }, (_, i) => `{{${i + 1}}}`).join(' ') })

describe('storeTemplateProblem', () => {
  it.each([
    [[body(2)], null],
    [[body(2), { type: 'BUTTONS', buttons: [{ type: 'QUICK_REPLY', text: 'Thanks' }] }], null],
    [[body(3)], 'This update fills 2 body variables, but the template has 3. Pick another template.'],
    [[{ type: 'HEADER', format: 'TEXT', text: 'Order {{1}}' }, body(2)], "This template has a header variable the store can't fill. Pick another template."],
    [
      [body(2), { type: 'BUTTONS', buttons: [{ type: 'URL', text: 'Track', url: 'https://example.com/{{1}}' }] }],
      "This template has a website button with a variable the store can't fill. Pick another template.",
    ],
    [[body(2), { type: 'BUTTONS', buttons: [{ type: 'COPY_CODE', example: 'SAVE10' }] }], "This template has an offer code button the store can't fill. Pick another template."],
    [[{ type: 'HEADER', format: 'LOCATION' }, body(2)], "Templates with a location header can't be sent from UpChatz yet. Pick another template."],
  ])('checks a packed-update template', (components, problem) => {
    expect(storeTemplateProblem({ components, category: 'UTILITY' }, 'packed')).toBe(problem)
  })
})

describe('notification templates the store can’t send', () => {
  it('shows a saved mapping’s problem with what to do', async () => {
    // The demo store maps order_shipped (three body variables, a header variable) to Shipped.
    expect(storeState(ids.sharmaSweets).settings.notification_templates.shipped).toBe(seedTemplates[0].id)
    signIn()
    renderDashboard(`${storePath}/notifications`)

    expect(
      await screen.findByText("This update can't be sent. This update fills 5 body variables, but the template has 3. Pick another template.", {}, lazy),
    ).toBeInTheDocument()
  })

  it('refuses a newly picked template the store can’t fill', async () => {
    signIn()
    const { user } = renderDashboard(`${storePath}/notifications`)

    await user.click(await screen.findByRole('combobox', { name: 'Template for Packed' }, lazy))
    // order_shipped (English and Hindi) has three body variables; Packed fills two.
    const options = await screen.findAllByRole('option', { name: /order_shipped/ })
    for (const option of options) {
      expect(option).toHaveAttribute('aria-disabled', 'true')
      expect(option).toHaveTextContent('This update fills 2 body variables, but the template has 3.')
    }
    await user.click(options[0])
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save templates' })).toBeDisabled())
  })
})
