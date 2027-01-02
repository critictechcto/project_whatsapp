import { describe, expect, it } from 'vitest'
import { describeDeliveryError } from './deliveryError'

describe('describeDeliveryError', () => {
  it('explains the payment method error in plain language', () => {
    const error = describeDeliveryError('131042', 'Business eligibility payment issue')
    expect(error.summary).toBe('Not delivered: there is a problem with your payment method at Meta.')
    expect(error.action).toMatch(/add funds/)
    expect(error.known).toBe(true)
    expect(error.anchor).toBe('code-131042')
  })

  it('says "Not sent" for a message stopped because the plan had ended, not a Meta error', () => {
    expect(describeDeliveryError('plan_ended', 'Not sent: your plan had ended')).toEqual({
      summary: 'Not sent: your plan had ended',
      action: 'Choose a plan to send messages again.',
      known: true,
      notSent: true,
      anchor: 'plan-ended',
    })
    expect(describeDeliveryError('trial_required').notSent).toBe(true)
  })

  it("explains the Meta experiment code instead of showing Meta's raw text", () => {
    const error = describeDeliveryError('130472', 'User’s number is part of an experiment')
    expect(error.summary).toBe('Not delivered: the customer is part of a Meta experiment.')
    expect(error.known).toBe(true)
    expect(error.anchor).toBe('code-130472')
  })

  it('says "Not confirmed" when Meta gave no clear answer, without an internal code', () => {
    expect(describeDeliveryError('network_unknown', 'No clear answer from Meta; delivery is unknown.')).toEqual({
      summary: "Not confirmed: Meta didn't confirm this message.",
      action: 'It may or may not have arrived. Check before sending again.',
      known: true,
      notSent: true,
      anchor: 'not-confirmed',
    })
    expect(describeDeliveryError('meta_unconfirmed', '(code=1) Possible server error').summary).toBe("Not confirmed: Meta didn't confirm this message.")
    // Code 1 reported by a status webhook after Meta accepted the message: a definite failure.
    expect(describeDeliveryError('1', 'Possible server error').summary).toBe('Not delivered: a temporary problem at Meta.')
  })

  it("falls back to Meta's message, then to a generic line, and links to the other-code section", () => {
    expect(describeDeliveryError('999999', 'Something odd happened')).toEqual({
      summary: 'Not delivered: Something odd happened',
      known: false,
      anchor: 'other-code',
    })
    expect(describeDeliveryError('', '  ').summary).toBe('Not delivered.')
    expect(describeDeliveryError(null).summary).toBe('Not delivered.')
  })
})
