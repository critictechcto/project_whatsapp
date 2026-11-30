import { formatPaise } from '../../../../lib/money'
import { useWorkspace } from '../../../../lib/workspace'
import { useMetaSpend } from '../../analytics/api'
import { currentMonth, formatPlainDate, monthLabel } from '../../analytics/metaSpend'
import { Card, CardError, CardLoading } from './OverviewCards'

const grouping = new Intl.NumberFormat('en-IN')

/** This month's estimated Meta charges (shared query with the analytics Meta charges tab and the payment banner). */
export function MetaSpendCard() {
  const { timeZone } = useWorkspace()
  const month = currentMonth(timeZone)
  const query = useMetaSpend(month)
  const report = query.data
  const freeTotal = report ? report.free_service_per_number * report.numbers.length : 0
  const freeUsed = report ? report.numbers.reduce((sum, number) => sum + number.service_free_used, 0) : 0

  return (
    <Card title="Meta charges this month" link={{ to: 'analytics?tab=meta', label: 'Details' }}>
      {query.isPending ? (
        <CardLoading />
      ) : query.isError || !report ? (
        <CardError error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <div className="flex flex-col gap-2">
          <p>
            <span className="block font-display text-2xl font-semibold tracking-[-0.02em] text-ink tabular-nums">
              {formatPaise(report.total_estimated_paise, { decimals: 2 })}
            </span>
            <span className="mt-0.5 block text-[13px] text-muted">Estimated for {monthLabel(month)} so far</span>
          </p>
          {report.numbers.length > 0 && (
            <p className="text-[13px] text-ink-2">
              {grouping.format(freeUsed)} of {grouping.format(freeTotal)} free service replies used
            </p>
          )}
          <p className="text-[12.5px] text-muted">
            Estimate — Meta bills your WhatsApp Business Account directly. Rates under Meta&apos;s current pricing, as of{' '}
            {formatPlainDate(report.rates_as_of)}.
          </p>
        </div>
      )}
    </Card>
  )
}
