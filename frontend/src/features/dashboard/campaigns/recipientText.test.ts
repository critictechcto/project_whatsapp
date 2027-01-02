import { describe, expect, it } from 'vitest'
import { NOT_SENT_CODES, failureLabel } from '../analytics/format'
import { HELD_TEXT, isHeld, isWaitingForSpeedLimit, recipientDetail } from './recipientText'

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
        "Not sent: the file was deleted or couldn't be read. Upload the file again and send a new message, or a new campaign for these contacts.",
      )
    }
  })
})

describe('Meta codes on recipients', () => {
  it('uses the same words as the inbox, ending with what to do', () => {
    expect(recipientDetail({ status: 'failed', skip_reason: 'per_user_marketing_limit', error_code: '131049' })).toBe(
      "Not delivered: Meta held this message back for this customer. Meta didn't deliver it to keep engagement healthy, for example because of its per-user marketing limit. Wait at least 24 hours before you try again.",
    )
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: '130472' })).toMatch(
      /^Not delivered: the customer is part of a Meta experiment\. .*same error\.$/,
    )
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: 'network_unknown' })).toMatch(/^UpChatz couldn't confirm it was sent\. /)
  })
})

describe('offer code errors', () => {
  it("explains a contact's own offer code that can't be sent", () => {
    expect(recipientDetail({ status: 'failed', skip_reason: '', error_code: 'invalid_offer_code' })).toBe(
      "Not sent: this contact's offer code is empty, longer than 20 characters or has spaces. Fix the contact's code or the fallback.",
    )
  })
})

describe("waiting after Meta's speed limit", () => {
  it('shows a queued recipient with 130429 as waiting, not failed', () => {
    const waiting = { status: 'queued' as const, skip_reason: '', error_code: '130429' }
    expect(isWaitingForSpeedLimit(waiting)).toBe(true)
    expect(recipientDetail(waiting)).toMatch(/^Waiting: Meta's speed limit\./)
  })

  it('still explains 130429 once the recipient failed', () => {
    const failed = { status: 'failed' as const, skip_reason: '', error_code: '130429' }
    expect(isWaitingForSpeedLimit(failed)).toBe(false)
    expect(recipientDetail(failed)).not.toMatch(/^Waiting/)
  })
})

describe('paused and cancelled campaigns', () => {
  it('shows a queued recipient of a paused campaign as held', () => {
    const queued = { status: 'queued' as const, skip_reason: '', error_code: '' }
    expect(isHeld(queued, 'paused')).toBe(true)
    expect(recipientDetail(queued, 'paused')).toBe(HELD_TEXT)
    expect(isHeld(queued, 'running')).toBe(false)
    expect(recipientDetail(queued, 'running')).toBe('')
  })

  it('explains a recipient skipped because the campaign was cancelled', () => {
    const skipped = { status: 'skipped' as const, skip_reason: 'cancelled', error_code: 'campaign_cancelled' }
    expect(recipientDetail(skipped, 'cancelled')).toBe('Skipped: the campaign was cancelled before this message was sent.')
  })
})
