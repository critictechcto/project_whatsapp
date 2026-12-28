import { render, screen } from '@testing-library/react'
import { FormProvider, useForm } from 'react-hook-form'
import { describe, expect, it } from 'vitest'
import { seedTemplates } from '../../../mocks/seed'
import { signIn } from '../../../test/render'
import { workspaceWrapper } from '../../../test/workspace'
import { automationTemplateProblem, offerCodeButton } from './components/offerCode'
import { SendTemplateForm } from './flows/editor/forms/MessageForms'
import { configSchemas } from './flows/editor/configSchemas'
import type { AutomationRule } from './api'
import { actionConfig, emptyAction, ruleSchema, ruleToForm } from './ruleForm'

/** diwali_offer_2026 (templates/mocks.ts): a picture header and a copy-code button. */
const OFFER_TEMPLATE_ID = 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d56'

describe('offer codes in rules', () => {
  const sendTemplate = (coupon_code: string) => ({ ...emptyAction('send_template'), template_id: OFFER_TEMPLATE_ID, coupon_code })

  it('sends the trimmed code with the action and leaves it out when blank', () => {
    expect(actionConfig(sendTemplate(' DIWALI26 '))).toMatchObject({ coupon_code: 'DIWALI26' })
    expect(actionConfig(sendTemplate(''))).not.toHaveProperty('coupon_code')
  })

  it('reads a saved code back', () => {
    const rule = {
      ...ruleToForm(null),
      actions: [{ type: 'send_template', config: { template_id: OFFER_TEMPLATE_ID, body_params: [], coupon_code: 'DIWALI26' } }],
    } as unknown as AutomationRule
    expect(ruleToForm(rule).actions[0].coupon_code).toBe('DIWALI26')
  })

  it('checks the code before saving', () => {
    const values = { ...ruleToForm(null), name: 'Offer', keywords: ['offer'], actions: [sendTemplate('SAVE 10')] }
    const result = ruleSchema.safeParse(values)
    expect(result.error?.issues.find((issue) => issue.path.join('.') === 'actions.0.coupon_code')?.message).toBe(
      "The offer code can't contain spaces.",
    )
  })
})

describe('offer codes in flows', () => {
  it('checks the step’s code', () => {
    const result = configSchemas.send_template.safeParse({ template_id: OFFER_TEMPLATE_ID, body_params: [], coupon_code: 'A'.repeat(21) })
    expect(result.error?.issues[0].message).toBe('The offer code can have at most 20 characters.')
    expect(configSchemas.send_template.safeParse({ template_id: OFFER_TEMPLATE_ID, body_params: [], coupon_code: 'A'.repeat(20) }).success).toBe(true)
  })

  function StepForm({ values }: { values: Record<string, unknown> }) {
    const methods = useForm({ defaultValues: values })
    return (
      <FormProvider {...methods}>
        <SendTemplateForm variables={[]} readOnly={false} />
      </FormProvider>
    )
  }

  it('asks for the offer code of a copy-code template', async () => {
    signIn()
    render(<StepForm values={{ template_id: OFFER_TEMPLATE_ID, body_params: [], coupon_code: 'DIWALI26' }} />, { wrapper: workspaceWrapper() })

    const code = await screen.findByRole('textbox', { name: /^Offer code/ }, { timeout: 10_000 })
    expect(code).toHaveValue('DIWALI26')
    expect(code).toHaveAttribute('maxLength', '20')
  })
})

describe('templates rules and flows can send', () => {
  it('refuses header and website-button variables, which they can’t fill', () => {
    // order_shipped: a text-header variable and a website button with a variable.
    expect(automationTemplateProblem(seedTemplates[0] as never)).toMatch(/can't fill a header variable/)
    expect(automationTemplateProblem(seedTemplates[1] as never)).toBeNull()
  })

  it('finds the copy-code button', () => {
    const offer = { components: [{ type: 'BODY', text: 'Hi' }, { type: 'BUTTONS', buttons: [{ type: 'COPY_CODE', example: 'DIWALI26' }] }] }
    expect(offerCodeButton(offer)?.index).toBe(0)
    expect(offerCodeButton({ components: [{ type: 'BODY', text: 'Hi' }] })).toBeUndefined()
  })
})
