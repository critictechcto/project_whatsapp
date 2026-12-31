import { formatInZone } from '../../../../lib/datetime'
import { formatNumber } from '../../../../lib/format'
import type { MessagingLimitLevel, MessagingLimitPortfolio } from './api'

/*
 * Plain words for the messaging limit estimate. Meta sets the limit and has no API for how much of
 * it is used, so every figure is "about" and the copy stays hedged ("set by Meta", "under Meta's
 * current rules").
 */

export const LIMIT_SET_BY_META = 'Limit set by Meta'

/** "About 180 of 250 customers left", "No limit from Meta", "Limit not known yet". */
export function limitHeadline(portfolio: MessagingLimitPortfolio): string {
  if (portfolio.level === 'unlimited') return 'No daily limit from Meta'
  if (portfolio.limit === null || portfolio.remaining === null) return 'Limit not known yet'
  const customers = portfolio.limit === 1 ? 'customer' : 'customers'
  return `About ${formatNumber(portfolio.remaining)} of ${formatNumber(portfolio.limit)} ${customers} left`
}

/** "About 70 customers messaged outside a chat in the last 24 hours." */
export function usedSentence(portfolio: MessagingLimitPortfolio): string {
  const count = formatNumber(portfolio.used)
  const customers = portfolio.used === 1 ? 'customer' : 'customers'
  return `About ${count} ${customers} messaged outside an open chat in the last 24 hours (estimate).`
}

/** One sentence for the level, or null when all is well. */
export function levelSentence(portfolio: MessagingLimitPortfolio): string | null {
  switch (portfolio.level) {
    case 'nearly_used':
      return 'Nearly used. Messages to customers who have an open chat with you still go out as usual.'
    case 'used_up':
      return "Used up for now. Meta may not deliver to new customers outside an open chat until room comes back."
    case 'unknown':
      return "Meta hasn't told us this account's limit yet. An admin can use Refresh from Meta on the WhatsApp page to ask again."
    case 'unlimited':
      return 'Under Meta’s current rules this portfolio can message any number of customers.'
    default:
      return null
  }
}

/** "Room comes back bit by bit … The next customer frees up at 3:40 pm." */
export function freesUpSentence(portfolio: MessagingLimitPortfolio, timeZone: string, now = Date.now()): string | null {
  if (portfolio.level === 'unlimited' || !portfolio.next_frees_up_at) return null
  const time = formatInZone(portfolio.next_frees_up_at, timeZone, 'h:mm a')
  // At most 24 hours ahead, so another day in the workspace's time zone is always tomorrow.
  const sameDay =
    formatInZone(portfolio.next_frees_up_at, timeZone, 'yyyy-MM-dd') === formatInZone(new Date(now).toISOString(), timeZone, 'yyyy-MM-dd')
  const at = sameDay ? time : `${time} tomorrow`
  const soon = portfolio.frees_up
    .filter((bucket) => Date.parse(bucket.until) <= now + 3 * 3_600_000)
    .reduce((sum, bucket) => sum + bucket.count, 0)
  const within = soon > 0 ? ` About ${formatNumber(soon)} free up in the next 3 hours.` : ''
  return `Room comes back bit by bit, 24 hours after each customer was messaged, not at midnight. The next one frees up at ${at}.${within}`
}

export function unknownPortfolioSentence(portfolio: MessagingLimitPortfolio): string | null {
  return portfolio.business_id
    ? null
    : "Meta didn't share which business portfolio this account belongs to, so we count this account on its own. If it shares a portfolio with another account, the real figure may be higher."
}

/** Bar tone and its share (0–1) of the limit used. */
export function meterTone(level: MessagingLimitLevel): 'accent' | 'amber' | 'signal' | 'muted' {
  if (level === 'used_up') return 'signal'
  if (level === 'nearly_used') return 'amber'
  if (level === 'ok') return 'accent'
  return 'muted'
}

export function usedShare(portfolio: MessagingLimitPortfolio): number | null {
  if (portfolio.limit === null || portfolio.limit <= 0) return null
  return Math.min(1, portfolio.used / portfolio.limit)
}

/** The points every limit display explains (docs/contracts/messaging-limits.md). */
export const howItIsCounted: readonly string[] = [
  'This is an estimate. Meta doesn’t show how much of the limit is used, so UpChatz counts the template messages it sent.',
  'Messages sent from another app, tool or account in the same business portfolio aren’t counted, so the real figure may be higher.',
  'Replies inside the 24-hour customer service window don’t use the limit. It counts different customers messaged outside an open chat.',
  'Room comes back gradually, 24 hours after each customer was messaged. It doesn’t reset at midnight.',
  'Meta sets the limit for the whole business portfolio, and every number in it shares it. Meta may raise it as you send good-quality messages.',
  'This is separate from error 131049, when Meta holds back a marketing message for one person. Meta publishes no number for that limit.',
]
