import { describe, expect, it } from 'vitest'
import {
  exampleValues,
  offerCodeError,
  offerCodeProblem,
  templatePreview,
  templateSendProblem,
  templateVariables,
  toSendParams,
} from './template'

const body = { type: 'BODY', text: 'Our Diwali sale is live, {{1}}.' }
const offer = {
  components: [
    body,
    {
      type: 'BUTTONS',
      buttons: [
        { type: 'QUICK_REPLY', text: 'Stop promotions' },
        { type: 'COPY_CODE', example: 'DIWALI26' },
      ],
    },
  ],
}

describe('templateSendProblem', () => {
  it.each([
    [[body, { type: 'CAROUSEL', cards: [] }], "Carousel templates can't be sent from UpChatz yet."],
    [[body, { type: 'LIMITED_TIME_OFFER', limited_time_offer: { has_expiration: true } }], "Limited-time offer templates can't be sent from UpChatz yet."],
    [[body, { type: 'BUTTONS', buttons: [{ type: 'MPM', text: 'View items' }] }], "Multi-product templates can't be sent from UpChatz yet."],
    [[body, { type: 'BUTTONS', buttons: [{ type: 'CATALOG', text: 'View catalog' }] }], "Catalog templates can't be sent from UpChatz yet."],
    [[{ type: 'HEADER', format: 'PRODUCT' }, body], "Templates with a product header can't be sent from UpChatz yet."],
    [[{ type: 'HEADER', format: 'LOCATION' }, body], "Templates with a location header can't be sent from UpChatz yet."],
  ])('names why a template can’t be sent', (components, problem) => {
    expect(templateSendProblem({ components })).toBe(problem)
  })

  it('has no problem for templates UpChatz can send', () => {
    expect(templateSendProblem(offer)).toBeNull()
    expect(templateSendProblem({ components: [{ type: 'HEADER', format: 'IMAGE' }, body] })).toBeNull()
    expect(templateSendProblem({ components: [{ type: 'HEADER', format: 'TEXT', text: 'Hi {{1}}' }, body] })).toBeNull()
  })
})

describe('offer codes', () => {
  it('asks for the copy-code button’s offer code with the sample as example', () => {
    const spec = templateVariables(offer)
    expect(spec.buttons).toEqual([{ index: 1, kind: 'copy_code', text: 'Copy offer code', names: [], example: 'DIWALI26' }])
    expect(exampleValues(offer).buttons).toEqual({ '1': 'DIWALI26' })
  })

  it('sends the code as the button parameter', () => {
    expect(toSendParams({ header: [], body: ['Asha'], buttons: { '1': 'DIWALI26' } })).toEqual({ body_params: ['Asha'], button_params: { '1': 'DIWALI26' } })
  })

  it.each([
    ['DIWALI26', null],
    ['A'.repeat(20), null],
    ['', 'Enter the offer code.'],
    ['   ', 'Enter the offer code.'],
    ['A'.repeat(21), 'The offer code can have at most 20 characters.'],
    ['SAVE 10', "The offer code can't contain spaces."],
  ])('checks %j', (code, error) => {
    expect(offerCodeError(code)).toBe(error)
  })

  it('checks the code of a template’s copy-code button only', () => {
    expect(offerCodeProblem(offer, { header: [], body: ['Asha'], buttons: { '1': 'SAVE 10' } })).toBe("The offer code can't contain spaces.")
    expect(offerCodeProblem({ components: [body] }, { header: [], body: ['Asha'], buttons: {} })).toBeNull()
  })
})

describe('authentication templates', () => {
  const otp = {
    components: [
      { type: 'BODY', add_security_recommendation: true },
      { type: 'BUTTONS', buttons: [{ type: 'OTP', otp_type: 'COPY_CODE', text: 'Copy code' }] },
    ],
  }

  it('take the code even before Meta’s text is synced', () => {
    expect(templateVariables(otp).body.names).toEqual(['1'])
    expect(templatePreview(otp, { header: [], body: ['482913'], buttons: {} }).body).toBe(
      '*482913* is your verification code. For your security, do not share this code.',
    )
  })
})
