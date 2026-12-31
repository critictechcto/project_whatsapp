import { useId } from 'react'
import { Button, Skeleton } from '../../../../components/app'
import { cn } from '../../../../lib/cn'
import { formatDateTime } from '../../../../lib/datetime'
import { formatNumber } from '../../../../lib/format'
import { useWorkspace } from '../../../../lib/workspace'
import { HelpLink } from '../../help/HelpLink'
import { MESSAGING_LIMIT_GUIDE_SLUG, useMessagingLimits, type MessagingLimitPortfolio } from './api'
import {
  freesUpSentence,
  howItIsCounted,
  levelSentence,
  LIMIT_SET_BY_META,
  limitHeadline,
  meterTone,
  unknownPortfolioSentence,
  usedSentence,
  usedShare,
} from './copy'

const barTones = {
  accent: 'bg-accent',
  amber: 'bg-amber',
  signal: 'bg-signal',
  muted: 'bg-muted/50',
} as const

const levelText = {
  accent: 'text-ink',
  amber: 'text-amber',
  signal: 'text-signal',
  muted: 'text-muted',
} as const

type MeterProps = {
  portfolio: MessagingLimitPortfolio
  /** Shorter copy for cards: no "how it is counted" list. */
  compact?: boolean
  /** List the numbers that share the limit (when there is more than one portfolio). */
  showNumbers?: boolean
}

/** One business portfolio's limit: "About 180 of 250 customers left (last 24 hours)" with a bar. */
export function MessagingLimitMeter({ portfolio, compact = false, showNumbers = false }: MeterProps) {
  const { timeZone } = useWorkspace()
  const headingId = useId()
  const tone = meterTone(portfolio.level)
  const share = usedShare(portfolio)
  const level = levelSentence(portfolio)
  const freesUp = freesUpSentence(portfolio, timeZone)
  const unknownPortfolio = unknownPortfolioSentence(portfolio)

  return (
    <div className="flex flex-col gap-2" data-level={portfolio.level}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <p id={headingId} className={cn('font-display text-base font-semibold tracking-[-0.01em]', levelText[tone])}>
          {limitHeadline(portfolio)}
          {share !== null && <span className="font-sans text-[13px] font-normal text-muted"> (last 24 hours)</span>}
        </p>
        <span className="text-[12px] text-muted">{LIMIT_SET_BY_META}</span>
      </div>

      {share !== null && (
        <div
          role="meter"
          aria-labelledby={headingId}
          aria-valuemin={0}
          aria-valuemax={portfolio.limit ?? 0}
          aria-valuenow={Math.min(portfolio.used, portfolio.limit ?? portfolio.used)}
          aria-valuetext={`About ${formatNumber(portfolio.used)} used of ${formatNumber(portfolio.limit ?? 0)}`}
          className="h-2 w-full overflow-hidden rounded-full bg-paper-2"
        >
          <div className={cn('h-full rounded-full', barTones[tone])} style={{ width: `${Math.max(share * 100, portfolio.used > 0 ? 2 : 0)}%` }} />
        </div>
      )}

      <p className="text-[13px] text-muted">{usedSentence(portfolio)}</p>
      {level && <p className={cn('text-[13px]', tone === 'amber' || tone === 'signal' ? levelText[tone] : 'text-muted')}>{level}</p>}
      {freesUp && <p className="text-[13px] text-muted">{freesUp}</p>}
      {unknownPortfolio && <p className="text-[13px] text-muted">{unknownPortfolio}</p>}
      {showNumbers && portfolio.numbers.length > 0 && (
        <p className="text-[12.5px] text-muted">
          Shared by{' '}
          {portfolio.numbers.map((number, index) => (
            <span key={number.id}>
              {index > 0 && ', '}
              <span className="font-mono text-ink-2">{number.display_phone_number}</span>
            </span>
          ))}
        </p>
      )}

      {compact && (
        <p className="text-[12.5px] text-muted">Estimate: messages sent from other apps aren&apos;t counted. Replies to open chats don&apos;t use it.</p>
      )}
      {!compact && (
        <details className="group mt-1 rounded-lg border border-line-2 bg-paper-2/40 px-3.5 text-[13px]">
          <summary className="flex min-h-10 cursor-pointer items-center font-medium text-ink pointer-coarse:min-h-11">How this is counted</summary>
          <ul className="mb-3 flex list-disc flex-col gap-1.5 pl-5 text-muted">
            {howItIsCounted.map((point) => (
              <li key={point}>{point}</li>
            ))}
            {portfolio.limit_synced_at && <li>Meta last told us the limit on {formatDateTime(portfolio.limit_synced_at, timeZone)}.</li>}
          </ul>
        </details>
      )}
      <HelpLink slug={MESSAGING_LIMIT_GUIDE_SLUG} className="touch-target self-start">
        How many customers can I message in a day?
      </HelpLink>
    </div>
  )
}

/** Every portfolio of the workspace, with loading, error and "no number" states. */
export function MessagingLimitPanel({ compact = false }: { compact?: boolean }) {
  const limits = useMessagingLimits()

  if (limits.isPending) {
    return (
      <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading the messaging limit">
        <Skeleton className="h-5 w-2/3" />
        <Skeleton className="h-2 w-full" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    )
  }
  if (limits.isError) {
    return (
      <div className="flex flex-col items-start gap-2">
        <p className="text-[13px] text-muted">Couldn&apos;t load the messaging limit.</p>
        <Button variant="secondary" size="sm" onClick={() => void limits.refetch()}>
          Try again
        </Button>
      </div>
    )
  }
  const portfolios = limits.data.portfolios
  if (portfolios.length === 0) {
    return <p className="text-[13px] text-muted">Connect a WhatsApp number to see how many customers you can message in 24 hours.</p>
  }
  return (
    <div className="flex flex-col gap-5">
      {portfolios.map((portfolio) => (
        <MessagingLimitMeter key={portfolio.key} portfolio={portfolio} compact={compact} showNumbers={portfolios.length > 1} />
      ))}
    </div>
  )
}
