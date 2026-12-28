import { describe, expect, it } from 'vitest'
import { NOT_SENT_CODES, failureLabel } from '../analytics/format'
import { recipientDetail } from './recipientText'

describe('recipientDetail', () => {
  it('says a recipient stopped because the plan had ended was not sent, not a Meta error', () => {
    const detail = recipientDetail({ status: 'failed', skip_reason: '', error_code: 'plan_ended' })
    expect(detail).toBe('Not sent: your plan had ended. Choose a plan to send messages again.')
    expect(detail).not.toMatch(/Meta/)
  })

  it('says the same kind of thing before the trial is paid', () => {
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: 'trial_required' })).toMatch(/^Not sent: the trial or a plan/)
  })

  it('still explains Meta codes', () => {
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: '999' })).toBe('Meta returned error 999.')
  })
})

describe('analytics failure labels', () => {
  it('labels messages UpChatz stopped as not sent, without a code', () => {
    expect(failureLabel('plan_ended')).toBe('Not sent: your plan had ended')
    expect(failureLabel('trial_required')).toBe("Not sent: the trial or a plan wasn't paid yet")
    expect(NOT_SENT_CODES.has('plan_ended')).toBe(true)
    expect(NOT_SENT_CODES.has('131049')).toBe(false)
  })
})

describe('header file errors', () => {
  it('explains a deleted header file in plain words', () => {
    for (const code of ['header_file_missing', 'media_unavailable']) {
      expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: code })).toBe(
        'Not sent: the header file was deleted. Upload it again and relaunch the campaign.',
      )
    }
  })
})

describe('offer code errors', () => {
  it("explains a contact's own offer code that can't be sent", () => {
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: 'invalid_offer_code' })).toBe(
      "Not sent: this contact's offer code is empty, longer than 20 characters or has spaces. Fix the contact's code or the fallback.",
    )
  })
})
