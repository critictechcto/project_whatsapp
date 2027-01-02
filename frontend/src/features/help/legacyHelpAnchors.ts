// Every help address and anchor that existed before the long guides were split (commit bd5fe15):
// the registry's headings of each guide, plus, on the failed-message guide, each code section's anchor
// and `code-<code>` for each of Meta's codes. Frozen on purpose: tests check that every one still
// lands on its text (registry.test.ts, HelpPages.test.tsx), so links in old emails, chats and search
// results keep working. Never edit it to make a test pass; add to it only if an old address is found.
// Used by tests only.
import { DEVELOPER_API_ERRORS } from '../../config/developerApiErrors'
import { failureSections, metaCodesOf, pageOf } from './failedMessages'
import { guideBySlug } from './registry'

export const LEGACY_HELP_ANCHORS: Record<string, readonly string[]> = {
  'how-setup-works': ['what-you-need', 'steps-in-order', 'what-costs-money', 'how-long', 'next'],
  'create-upchatz-account': ['before-you-start', 'create-account', 'confirm-email', 'before-the-trial', 'problems', 'next'],
  'words-explained': ['meta-words', 'whatsapp-words', 'upchatz-words', 'next'],
  'facebook-account': ['before-you-start', 'create-account', 'two-factor', 'problems', 'next'],
  'meta-business-portfolio': ['before-you-start', 'create-portfolio', 'already-have-one', 'problems', 'next'],
  'meta-business-details': ['before-you-start', 'edit-details', 'match-documents', 'problems', 'next'],
  'choose-phone-number': ['what-works', 'check-number', 'landline', 'how-many', 'next'],
  'number-already-on-whatsapp': [
    'choose', 'use-another-number', 'delete-whatsapp-account', 'another-provider', 'problems', 'next',
  ],
  'connect-whatsapp-number': ['before-you-start', 'open-connect', 'meta-window', 'after-connecting', 'problems', 'next'],
  'whatsapp-display-name': ['rules', 'examples', 'check-status', 'change-name', 'next'],
  'meta-payment-method': [
    'before-you-start', 'choose-upi-or-card', 'add-card', 'add-upi', 'without-payment', 'paid-twice', 'problems',
    'next',
  ],
  'upchatz-trial-and-plans': ['how-it-works', 'start-trial', 'choose-plan', 'auto-pay', 'cancel', 'next'],
  'first-message': ['before-you-start', 'test-message', 'service-window', 'templates', 'problems', 'next'],
  'messaging-limit': [
    'what-it-is', 'levels', 'see-whats-left', 'comes-back', 'raise', 'when-meta-restricts', 'per-person-limit', 'next',
  ],
  'developer-api': [
    'before-you-start', 'how-it-works', 'create-key', 'template-categories', 'permission', 'send', 'reference',
    'results', 'limits', 'errors', 'key-safe', 'key-leaked',
  ],
  'meta-business-verification': ['do-you-need-it', 'documents', 'verify', 'after', 'problems', 'next'],
  'setup-problems': ['signing-up', 'number-and-code', 'name-and-payments', 'sending', 'next'],
  'message-not-delivered': [
    'find-your-code', 'customer', 'marketing-rules', 'template', 'your-account', 'payment', 'stopped-by-upchatz',
    'meta-problem', 'other-code', 'code-131026', 'code-1026', 'code-131050', 'code-131056', 'code-131021',
    'code-131049', 'code-130472', 'code-131066', 'code-131064', 'code-131047', 'code-470', 'code-132000', 'code-132001',
    'code-132005', 'code-132007', 'code-132012', 'code-132015', 'code-132016', 'code-131009', 'code-131008', 'code-100',
    'code-135000', 'code-131051', 'code-131053', 'code-131048', 'code-131031', 'code-368', 'code-130497', 'code-133010',
    'code-131045', 'code-33', 'code-131037', 'code-190', 'code-0', 'code-10', 'code-3', 'code-131005', 'code-200',
    'code-131042', 'plan-ended', 'template-now-marketing', 'plan-lost-campaigns', 'api-template-not-supported',
    'api-key-cancelled', 'trial-required', 'not-connected', 'opted-out', 'no-opt-in', 'template-not-approved',
    'file-missing', 'values-dont-fit', 'offer-code', 'not-confirmed', 'code-131000', 'code-131016', 'code-133004',
    'code-1', 'code-2', 'code-130429', 'code-80007', 'code-4', 'code-17', 'code-32', 'code-613', 'code-131057',
  ],
}

/**
 * The ids a link can land on in a page, as far as the registry and the shared lists know: its
 * headings, on a failed-message page each code's section and each of Meta's codes in it (`#code-368`),
 * and on the API's error page one entry per code (`#error-invalid_phone`).
 */
export function linkableAnchors(slug: string): string[] {
  const guide = guideBySlug(slug)
  if (!guide) return []
  const ids = guide.headings.map((heading) => heading.id)
  for (const section of failureSections) {
    if (pageOf(section) === slug) ids.push(section.anchor, ...metaCodesOf(section.anchor).map((code) => `code-${code}`))
  }
  if (slug === 'api-error-codes') ids.push(...DEVELOPER_API_ERRORS.map((error) => `error-${error.code}`))
  return ids
}
