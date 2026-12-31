import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../../api/client'
import type { Schemas } from '../../../../api/types'
import { useWorkspace } from '../../../../lib/workspace'
import { whatsappKeys } from '../queries'

export type MessagingLimits = Schemas['MessagingLimits']
export type MessagingLimitPortfolio = Schemas['MessagingLimitPortfolio']
export type MessagingLimitLevel = Schemas['MessagingLimitLevelEnum']

/** The help guide about the limit (features/help). */
export const MESSAGING_LIMIT_GUIDE_SLUG = 'messaging-limit'

export const messagingLimitsKey = (workspaceId: string) => whatsappKeys.custom(workspaceId, 'messaging-limits')

/**
 * Estimated use of Meta's messaging limit per business portfolio (docs/contracts/messaging-limits.md).
 * The backend caches it for a minute, so it is refreshed every few minutes while a page shows it.
 */
export function useMessagingLimits(enabled = true) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: messagingLimitsKey(workspaceId),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/whatsapp/messaging-limits/', { signal })),
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
    enabled,
  })
}

/** The portfolio a sending number belongs to, when the report lists it. */
export function portfolioForNumber(limits: MessagingLimits | undefined, phoneNumberId: string | undefined) {
  if (!limits || !phoneNumberId) return undefined
  return limits.portfolios.find((portfolio) => portfolio.numbers.some((number) => number.id === phoneNumberId))
}

/**
 * Whether an audience of `eligible` customers is bigger than the estimated room left. Unknown and
 * unlimited portfolios never warn. Only a warning: launching is never blocked.
 */
export function audienceExceedsRoom(portfolio: MessagingLimitPortfolio | undefined, eligible: number | undefined): boolean {
  if (!portfolio || eligible === undefined || portfolio.remaining === null) return false
  if (portfolio.level === 'unlimited' || portfolio.level === 'unknown') return false
  return eligible > portfolio.remaining
}
