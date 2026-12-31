import type { Tone } from '../../../components/app'
import type { Schemas } from '../../../api/types'

/**
 * Plain-language copy for values that come from Meta. Meta changes these rules from time to time,
 * so wording stays hedged ("set by Meta", "under Meta's current rules").
 */

const tierCustomers: Record<string, string | null> = {
  TIER_50: '50',
  TIER_250: '250',
  TIER_1K: '1,000',
  TIER_2K: '2,000',
  TIER_10K: '10,000',
  TIER_100K: '1,00,000',
  TIER_UNLIMITED: null,
}

/** "Up to 1,000 customers / 24h" for a Meta messaging limit tier. Blank or `TIER_NOT_SET`: not known yet. */
export function tierLabel(tier: string): string {
  if (!tier || tier === 'TIER_NOT_SET') return 'Not known yet'
  if (!(tier in tierCustomers)) return tier.replace(/^TIER_/, '').replace(/_/g, ' ')
  const customers = tierCustomers[tier]
  return customers ? `Up to ${customers} customers / 24h` : 'Unlimited'
}

export const tierExplanation =
  "Under Meta's current rules, the messaging limit is how many different customers your business portfolio can message outside an open chat in a moving 24 hours. All your numbers in the portfolio share it, and replies inside the 24-hour window don't use it. Meta may raise it as you send good-quality messages."

export const qualityExplanations: Record<Schemas['PhoneQualityRatingEnum'], string> = {
  GREEN: 'Customers are responding well to your messages.',
  YELLOW: 'Meta has seen some negative feedback, such as blocks or reports. Review who you message and how often.',
  RED: "Meta has seen a lot of negative feedback. Meta may limit sending if quality doesn't improve.",
  UNKNOWN: "Meta hasn't rated this number yet, usually because it has sent few messages.",
}

const nameStatuses: Record<string, { label: string; tone: Tone } | null> = {
  APPROVED: null,
  AVAILABLE_WITHOUT_REVIEW: null,
  NONE: null,
  PENDING_REVIEW: { label: 'Name in review', tone: 'amber' },
  DECLINED: { label: 'Name declined', tone: 'red' },
  EXPIRED: { label: 'Name expired', tone: 'red' },
}

/** Badge for Meta's display-name review, or null when there's nothing to flag. */
export function nameStatusBadge(nameStatus: string): { label: string; tone: Tone } | null {
  if (!nameStatus) return null
  if (nameStatus in nameStatuses) return nameStatuses[nameStatus]
  return { label: `Name: ${nameStatus.replace(/_/g, ' ').toLowerCase()}`, tone: 'neutral' }
}

export const onboardingBadges: Record<Schemas['WabaOnboardingStatusEnum'], { label: string; tone: Tone }> = {
  code_exchanged: { label: 'Connecting', tone: 'blue' },
  subscribing: { label: 'Connecting', tone: 'blue' },
  registering: { label: 'Registering number', tone: 'blue' },
  completed: { label: 'Connected', tone: 'green' },
  failed: { label: 'Setup failed', tone: 'red' },
}

/**
 * Plain advice for errors Meta shows in its signup window, by Meta's error code. The codes mean the
 * number is on WhatsApp or the WhatsApp Business app, which UpChatz can't connect as it is.
 */
const numberInUse = {
  title: 'This number is already on WhatsApp',
  advice:
    'Use another number that isn’t on WhatsApp or the WhatsApp Business app. Or, to use this one, back up your chats, delete the WhatsApp account on that number, wait a few minutes and try again.',
}
const signupErrors: Record<string, { title: string; advice: string }> = {
  '3441069': numberInUse,
  '3441070': numberInUse,
  '3441072': numberInUse,
}

export function signupErrorAdvice(code: string): { title: string; advice: string } | null {
  return Object.hasOwn(signupErrors, code) ? signupErrors[code] : null
}

/** Meta's error code when the number already has another two-step verification PIN. */
export const PIN_MISMATCH_CODE = 133005

/** Whether Meta refused a number's registration because of its two-step verification PIN. */
export function needsTwoStepPin(number: Pick<Schemas['PhoneNumber'], 'registration_status' | 'last_error_code'>): boolean {
  return number.registration_status === 'failed' && number.last_error_code === PIN_MISMATCH_CODE
}

export type SetupStepState = 'done' | 'current' | 'pending'

/** Progress steps after Meta's signup window closes, driven by `onboarding_status`. */
export function setupSteps(status: Schemas['WabaOnboardingStatusEnum'] | null): { label: string; state: SetupStepState }[] {
  const reached = status === null ? 1 : { code_exchanged: 1, subscribing: 1, registering: 2, completed: 4, failed: 1 }[status]
  const labels = [
    'Signed in with Meta and chose your business',
    'Connecting your WhatsApp Business Account',
    'Registering your phone number with the Cloud API',
    'Ready to send and receive messages',
  ]
  return labels.map((label, index) => ({
    label,
    state: index < reached ? 'done' : index === reached && status !== 'failed' ? 'current' : 'pending',
  }))
}
