import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { MessageTemplate } from '../../../api/types'
import { signIn } from '../../../test/render'
import { workspaceWrapper } from '../../../test/workspace'
import { TemplatePicker } from './TemplatePicker'
import { TemplateVariableForm } from './TemplateVariableForm'
import { emptyVariableValues, type TemplateVariableValues } from './template'

/** Seeded in templates/mocks.ts: a synced carousel and a location-header template, both approved. */
const CAROUSEL_ID = 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d5c'
const LOCATION_ID = 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d5d'

describe('TemplatePicker', () => {
  it("lists templates UpChatz can't send as disabled, with the reason", async () => {
    signIn()
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<TemplatePicker aria-label="Template" value={null} onChange={onChange} />, { wrapper: workspaceWrapper() })

    await user.click(screen.getByRole('combobox', { name: 'Template' }))
    const carousel = await screen.findByRole('option', { name: /new_arrivals_carousel/ })
    expect(carousel).toHaveAttribute('aria-disabled', 'true')
    expect(carousel).toHaveTextContent("Carousel templates can't be sent from UpChatz yet.")
    expect(await screen.findByRole('option', { name: /shop_location/ })).toHaveTextContent('location header')

    await user.click(carousel)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('applies the page’s own rule too', async () => {
    signIn()
    const user = userEvent.setup()
    render(
      <TemplatePicker
        aria-label="Template"
        value={null}
        onChange={() => {}}
        problemFor={(template) => (template.name === 'cod_confirmation' ? 'Not here.' : null)}
        status="PAUSED"
      />,
      { wrapper: workspaceWrapper() },
    )

    await user.click(screen.getByRole('combobox', { name: 'Template' }))
    const option = await screen.findByRole('option', { name: /cod_confirmation/ })
    expect(option).toHaveAttribute('aria-disabled', 'true')
    expect(option).toHaveTextContent('Not here.')
  })

  it('says why a saved choice can’t be sent', async () => {
    signIn()
    render(<TemplatePicker aria-label="Template" value={LOCATION_ID} onChange={() => {}} />, { wrapper: workspaceWrapper() })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Templates with a location header can't be sent from UpChatz yet. Choose another template.",
    )
  })

  it('stays quiet about a carousel when the page says it itself', async () => {
    signIn()
    render(<TemplatePicker aria-label="Template" value={CAROUSEL_ID} onChange={() => {}} showSelectedProblem={false} />, {
      wrapper: workspaceWrapper(),
    })

    await screen.findByText('new_arrivals_carousel')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})

const offerTemplate: Pick<MessageTemplate, 'components' | 'name'> = {
  name: 'diwali_offer',
  components: [
    { type: 'BODY', text: 'Happy Diwali, {{1}}!' },
    { type: 'BUTTONS', buttons: [{ type: 'COPY_CODE', example: 'DIWALI26' }] },
  ],
}

function OfferForm() {
  const [values, setValues] = useState<TemplateVariableValues>(emptyVariableValues)
  return <TemplateVariableForm template={offerTemplate} value={values} onChange={setValues} showPreview={false} />
}

describe('TemplateVariableForm', () => {
  it('asks for the offer code of a copy-code button and checks it', async () => {
    const user = userEvent.setup()
    render(<OfferForm />)

    const code = screen.getByRole('textbox', { name: /^Offer code/ })
    expect(code).toHaveAttribute('maxLength', '20')
    expect(code).toHaveAttribute('placeholder', 'DIWALI26')
    await user.type(code, 'SAVE 10')
    expect(screen.getByText("The offer code can't contain spaces.")).toBeInTheDocument()

    await user.clear(code)
    await user.type(code, 'SAVE10')
    expect(screen.queryByText("The offer code can't contain spaces.")).not.toBeInTheDocument()
  })
})
