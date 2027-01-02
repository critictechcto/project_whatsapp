import { describe, expect, it } from 'vitest'
import {
  FAILURE_GUIDE_SLUG,
  FAILURE_PAGES,
  failureCodeInfo,
  failureCodes,
  failureHelpAnchor,
  failureHelpSlug,
  failureLabelOf,
  failureSummary,
  isUpchatzCode,
  OTHER_CODE_ANCHOR,
} from './failureCodes'

describe('failure code list', () => {
  it('lists each code once, with an anchor and plain short text', () => {
    const codes = failureCodes.flatMap((entry) => entry.codes)
    expect(new Set(codes).size).toBe(codes.length)
    for (const entry of failureCodes) {
      expect(entry.codes.length).toBeGreaterThan(0)
      expect(entry.anchor).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/)
      // A reason reads after "Not delivered:", so it starts lower case unless it starts with a name.
      expect(entry.reason).toMatch(/^([a-z]|Meta |Meta's |UpChatz |WhatsApp )/)
      expect(entry.reason).not.toMatch(/\.$/)
      expect(entry.explanation).toMatch(/^[A-Z].*\.$/)
      expect(entry.explanation.length).toBeLessThanOrEqual(160)
    }
  })

  it('anchors Meta codes as code-<number>, and UpChatz codes without a number', () => {
    for (const entry of failureCodes) {
      if (isUpchatzCode(entry.codes[0])) {
        for (const code of entry.codes) expect(code).toMatch(/^[a-z_]+$/)
      } else {
        expect(entry.anchor).toBe(`code-${entry.codes[0]}`)
        for (const code of entry.codes) expect(code).toMatch(/^\d+$/)
      }
    }
  })

  it('knows every code the dashboard explained before, including 130472 in the inbox', () => {
    const earlier = [
      '131042', '131047', '470', '131026', '131049', '131050', '131048', '131056', '131031', '1026', '130472',
      'plan_ended', 'trial_required', 'network_unknown', 'header_file_missing', 'media_unavailable', 'invalid_offer_code', 'invalid_parameters',
    ]
    for (const code of earlier) expect(failureCodeInfo(code), code).toBeDefined()
  })

  it('says that the codes which pause campaigns pause them', () => {
    // docs/contracts/messaging-limits.md: number- or account-level codes pause running campaigns.
    for (const code of ['131048', '131064', '131031', '131042', '133010', '131045', '131037', '131057']) {
      expect(failureCodeInfo(code)?.explanation, code).toMatch(/campaigns (on this (number|account) )?pause/i)
    }
    expect(failureHelpAnchor('131037')).toBe('code-131037')
    // True whether or not Meta confirmed it: Failed with Retry registration, or contact us.
    expect(failureCodeInfo('133010')?.explanation).toMatch(/shows it as Failed, retry there; if not, contact us/)
    expect(failureHelpAnchor('131045')).toBe('code-133010')
    // Per-person codes never pause a campaign.
    for (const code of ['131026', '130472', '131049', '131050', '131047']) {
      expect(failureCodeInfo(code)?.explanation, code).not.toMatch(/pause/i)
    }
  })

  it('words the outcome: not delivered, not sent, or not confirmed', () => {
    expect(failureSummary(failureCodeInfo('131026')!)).toBe("Not delivered: the number isn't on WhatsApp or can't get messages.")
    expect(failureSummary(failureCodeInfo('plan_ended')!)).toBe('Not sent: your plan had ended')
    expect(failureSummary(failureCodeInfo('network_unknown')!)).toBe("UpChatz couldn't confirm it was sent.")
    expect(failureLabelOf(failureCodeInfo('131049')!)).toBe('Meta held this message back for this customer')
    expect(failureLabelOf(failureCodeInfo('trial_required')!)).toBe("Not sent: the trial or a plan wasn't paid yet")
  })

  it('sends unknown or empty codes to the other-code section', () => {
    expect(failureHelpAnchor('131026')).toBe('code-131026')
    expect(failureHelpAnchor('368')).toBe('code-131031')
    // Meta's permission codes 200-299 share the lost-access section.
    expect(failureHelpAnchor('250')).toBe('code-190')
    // UpChatz codes without a section of their own: Another code, and never shown as a code.
    expect(failureHelpAnchor('invalid')).toBe(OTHER_CODE_ANCHOR)
    expect(isUpchatzCode('invalid')).toBe(true)
    expect(isUpchatzCode('graph_error')).toBe(true)
    for (const entry of failureCodes) if (entry.anchor === OTHER_CODE_ANCHOR) expect(isUpchatzCode(entry.codes[0])).toBe(true)
    expect(failureHelpAnchor('999999')).toBe(OTHER_CODE_ANCHOR)
    expect(failureHelpAnchor('')).toBe(OTHER_CODE_ANCHOR)
    expect(failureHelpAnchor(null)).toBe(OTHER_CODE_ANCHOR)
    expect(isUpchatzCode('131026')).toBe(false)
    expect(isUpchatzCode('plan_ended')).toBe(true)
    expect(isUpchatzCode('999999')).toBe(false)
  })

  it('puts every section on the page of its cause, and codes not listed on the overview', () => {
    for (const entry of failureCodes) {
      expect(Object.keys(FAILURE_PAGES), entry.anchor).toContain(entry.page)
      // Only "Another code" is on the overview; every other section is on a cause's page.
      expect(entry.page === 'overview', entry.anchor).toBe(entry.anchor === OTHER_CODE_ANCHOR)
    }
    // Entries sharing a section share its page.
    for (const entry of failureCodes) {
      for (const other of failureCodes.filter((item) => item.anchor === entry.anchor)) expect(other.page, entry.anchor).toBe(entry.page)
    }
    expect(failureHelpSlug('131026')).toBe('failed-customer-number')
    expect(failureHelpSlug('131049')).toBe('failed-marketing-rules')
    expect(failureHelpSlug('131047')).toBe('failed-template-or-message')
    expect(failureHelpSlug('368')).toBe('failed-account-or-payment')
    expect(failureHelpSlug('131042')).toBe('failed-account-or-payment')
    expect(failureHelpSlug('250')).toBe('failed-account-or-payment')
    expect(failureHelpSlug('plan_ended')).toBe('failed-stopped-by-upchatz')
    expect(failureHelpSlug('130429')).toBe('failed-meta-problem')
    for (const code of ['invalid', '999999', '', null]) expect(failureHelpSlug(code)).toBe(FAILURE_GUIDE_SLUG)
  })
})
