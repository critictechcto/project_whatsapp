import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { signIn } from '../../../test/render'
import { workspaceWrapper } from '../../../test/workspace'
import type { VariableSource } from './api'
import { RadioCards } from './components/RadioCards'
import { VariableSourceFields } from './components/VariableSourceFields'
import { attributeValue, mappingToApi, normaliseMapping, resolveSource } from './variables'
import { wizardSchema } from './wizardSchema'

const offerTemplate = {
  components: [
    { type: 'BODY', text: 'Happy Diwali, {{1}}!' },
    {
      type: 'BUTTONS',
      buttons: [
        { type: 'URL', text: 'Shop', url: 'https://sharmasweets.in/{{1}}' },
        { type: 'COPY_CODE', example: 'DIWALI26' },
      ],
    },
  ],
}

describe('offer codes in campaigns', () => {
  it('marks the copy-code button and keeps a saved per-contact code source', () => {
    const mapping = normaliseMapping(offerTemplate, {
      header: null,
      body: [],
      buttons: [{ index: '1', source: { source: 'attribute', value: 'coupon', fallback: 'WELCOME10' } }],
    })

    expect(mapping.buttons).toEqual([
      { index: '0', kind: 'url', source: { source: 'static', value: '', fallback: '' } },
      { index: '1', kind: 'copy_code', source: { source: 'attribute', value: 'coupon', fallback: 'WELCOME10' } },
    ])
    // The kind is the form's own; the API gets the sources by index.
    expect(mappingToApi(mapping).buttons).toEqual({
      '0': { source: 'static', value: '', fallback: '' },
      '1': { source: 'attribute', value: 'coupon', fallback: 'WELCOME10' },
    })
  })

  it('defaults a new copy-code button to fixed text', () => {
    expect(normaliseMapping(offerTemplate).buttons[1]).toEqual({ index: '1', kind: 'copy_code', source: { source: 'static', value: '', fallback: '' } })
  })

  it("leaves each contact's own code to the send", () => {
    const result = wizardSchema.shape.variable_mapping.safeParse({
      header: null,
      body: [],
      buttons: [{ index: '0', kind: 'copy_code', source: { source: 'attribute', value: 'coupon', fallback: 'WELCOME10' } }],
    })
    expect(result.success).toBe(true)
  })

  it.each([
    ['DIWALI26', undefined],
    ['SAVE 10', "The offer code can't contain spaces."],
    // Meta takes 20 for coupon templates, so campaigns saved with a 16-20 character code keep working.
    ['A'.repeat(18), undefined],
    ['A'.repeat(21), 'The offer code can have at most 20 characters.'],
  ])('checks the code %j', (code, message) => {
    const result = wizardSchema.shape.variable_mapping.safeParse({
      header: null,
      body: [],
      buttons: [{ index: '0', kind: 'copy_code', source: { source: 'static', value: code, fallback: '' } }],
    })

    const issue = result.error?.issues.find((entry) => entry.path.join('.') === 'buttons.0.source.value')
    expect(issue?.message).toBe(message)
  })
})

describe('attribute keys', () => {
  it('match without regard to case, as when sending', () => {
    expect(attributeValue({ city: 'Pune' }, 'City')).toBe('Pune')
    expect(attributeValue({ City: 'Agra', city: 'Pune' }, 'City')).toBe('Agra')
    expect(attributeValue({ city: 'Pune' }, 'town')).toBeUndefined()
    const source: VariableSource = { source: 'attribute', value: 'City', fallback: 'your city' }
    expect(resolveSource(source, { phone_e164: '+919800000001', attributes: { city: 'Pune' } })).toBe('Pune')
  })

  function AttributeSource() {
    const [value, setValue] = useState<VariableSource>({ source: 'attribute', value: '', fallback: 'there' })
    return <VariableSourceFields label="Body {{1}}" value={value} onChange={setValue} />
  }

  it('offers the keys the workspace’s contacts use, and still takes a typed key', async () => {
    signIn()
    const user = userEvent.setup()
    const { container } = render(<AttributeSource />, { wrapper: workspaceWrapper() })

    const key = screen.getByRole('combobox', { name: /^Attribute key/ })
    expect(await screen.findByText('Pick a key your contacts have, or type one.')).toBeInTheDocument()
    const list = container.querySelector(`datalist#${CSS.escape(key.getAttribute('list') ?? '')}`)
    const keys = [...(list?.querySelectorAll('option') ?? [])].map((option) => option.getAttribute('value'))
    expect(keys).toContain('city')

    await user.type(key, 'loyalty_tier')
    expect(screen.getByText('No contact has this attribute yet, so everyone gets the fallback.')).toBeInTheDocument()
    await user.clear(key)
    await user.type(key, 'CITY')
    expect(screen.getByText('Pick a key your contacts have, or type one.')).toBeInTheDocument()
  })
})

describe('touch targets', () => {
  it('gives each radio card a 44 px height on touch screens', () => {
    render(
      <RadioCards
        legend="When"
        value="now"
        onChange={() => {}}
        options={[
          { value: 'now', label: 'Now' },
          { value: 'later', label: 'Later' },
        ]}
      />,
    )
    for (const radio of within(screen.getByRole('group', { name: 'When' })).getAllByRole('radio')) {
      expect(radio.closest('label')).toHaveClass('pointer-coarse:min-h-11')
    }
  })
})
