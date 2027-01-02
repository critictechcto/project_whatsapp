import { ExternalLink, Phone } from 'lucide-react'
import { useId } from 'react'
import { EmptyState, Select, Table, type Column } from '../../../../components/app'
import type { Schemas } from '../../../../api/types'
import { metaFees } from '../../../../config/site'
import { formatPaise } from '../../../../lib/money'
import { useWorkspace } from '../../../../lib/workspace'
import { useMetaSpend } from '../api'
import { categoryLabel, formatNumber } from '../format'
import { currentMonth, formatPlainDate, monthLabel, monthOptions, WHATSAPP_MANAGER_URL } from '../metaSpend'
import { PaymentIssueBanner } from './PaymentIssueBanner'
import { Panel, ReportError, ReportSkeleton } from './ReportStates'

type MetaSpendNumber = Schemas['AnalyticsMetaSpendNumber']
type MetaSpendCategory = Schemas['AnalyticsMetaSpendCategory']

const num = (value: number) => <span className="tabular-nums">{formatNumber(value)}</span>

const columns: Column<MetaSpendCategory>[] = [
  { id: 'category', header: 'Category', cell: (row) => <span className="font-medium text-ink">{categoryLabel(row.category)}</span> },
  { id: 'messages', header: 'Messages', align: 'right', cell: (row) => num(row.messages) },
  { id: 'billable', header: 'Billable', align: 'right', cell: (row) => num(row.billable) },
  {
    id: 'estimate',
    header: 'Estimated',
    align: 'right',
    cell: (row) => <span className="whitespace-nowrap tabular-nums">{formatPaise(row.estimated_paise, { decimals: 2 })}</span>,
  },
]

function NumberUsage({ usage, freeService }: { usage: MetaSpendNumber; freeService: number }) {
  const unknown = usage.categories.reduce((sum, row) => sum + row.unknown, 0)
  return (
    <Panel
      title={usage.display_phone_number}
      description={
        <>
          Estimated <span className="font-medium text-ink tabular-nums">{formatPaise(usage.estimated_paise, { decimals: 2 })}</span> ·{' '}
          {formatNumber(usage.service_free_used)} of {formatNumber(freeService)} free service replies used
        </>
      }
    >
      {usage.categories.length === 0 ? (
        <p className="rounded-xl border border-line bg-card px-4 py-3 text-sm text-muted">No messages sent from this number in this month.</p>
      ) : (
        <Table
          caption={`Messages and estimated Meta charges for ${usage.display_phone_number}`}
          columns={columns}
          rows={usage.categories}
          getRowId={(row) => row.category}
        />
      )}
      {unknown > 0 && (
        <p className="text-[13px] text-muted">
          {unknown === 1 ? '1 message is' : `${formatNumber(unknown)} messages are`} still waiting for Meta&apos;s pricing and{' '}
          {unknown === 1 ? "isn't" : "aren't"} counted yet.
        </p>
      )}
    </Panel>
  )
}

/**
 * Estimated Meta charges for a calendar month, per connected number and category. Any member on any
 * plan sees it: UpChatz never bills these charges, Meta bills the business's own WhatsApp Business Account.
 */
export function MetaSpendReport({ month, onMonthChange }: { month: string; onMonthChange: (month: string) => void }) {
  const { timeZone } = useWorkspace()
  const query = useMetaSpend(month)
  const selectId = useId()
  const current = currentMonth(timeZone)
  const report = query.data
  const rates = report
    ? Object.entries(report.rates)
        .map(([category, rate]) => `${categoryLabel(category)} ₹${rate}`)
        .join(' · ')
    : ''

  return (
    <section aria-labelledby={`${selectId}-title`} className="flex flex-col gap-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h2 id={`${selectId}-title`} className="font-display text-lg font-semibold tracking-[-0.01em] text-ink">
            Meta charges
          </h2>
          <p className="mt-0.5 max-w-2xl text-sm text-muted">
            An estimate of what Meta bills your WhatsApp Business Account for messages, by calendar month in your workspace time zone. The
            date range above doesn&apos;t apply here.
          </p>
        </div>
        <div className="flex flex-col gap-1 sm:w-60">
          <label htmlFor={selectId} className="text-[13px] font-medium text-ink">
            Month
          </label>
          <Select id={selectId} value={month} onChange={(event) => onMonthChange(event.target.value)} options={monthOptions(current)} />
        </div>
      </div>

      {query.isPending ? (
        <ReportSkeleton blocks={1} />
      ) : query.isError || !report ? (
        <ReportError title="Couldn't load the Meta charges estimate" error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <>
          {month === current && <PaymentIssueBanner active={report.payment_issue.active} failedLast7Days={report.payment_issue.failed_last_7_days} />}

          <div className="rounded-xl border border-line bg-card p-5">
            <p className="text-[13px] text-muted">Estimated total for {monthLabel(report.month)}</p>
            <p className="mt-1 font-display text-3xl font-semibold tracking-[-0.02em] text-ink tabular-nums">
              {formatPaise(report.total_estimated_paise, { decimals: 2 })}
            </p>
            <p className="mt-2 text-sm text-ink-2">Estimate — Meta bills your WhatsApp Business Account directly.</p>
            <p className="mt-1 text-[13px] text-muted">
              Worked out from the pricing Meta reports for each message and the per-message rates under Meta&apos;s current pricing for
              India, as of {formatPlainDate(report.rates_as_of)}, before GST. Your Meta invoice is the final amount.
            </p>
            {rates && (
              <p className="mt-1 text-[13px] text-muted">
                Rates per message: {rates}. {metaFees.ratesChange}
              </p>
            )}
            <p className="mt-1 text-[13px] text-muted">{metaFees.serviceWindow}</p>
          </div>

          {report.numbers.length === 0 ? (
            <EmptyState
              icon={<Phone />}
              title="No WhatsApp number connected"
              description="Connect a number to see the messages Meta charges for."
            />
          ) : (
            report.numbers.map((usage) => <NumberUsage key={usage.phone_number_id} usage={usage} freeService={report.free_service_per_number} />)
          )}

          <p className="text-[13px] text-muted">
            {metaFees.billedByMeta}{' '}
            <a
              href={WHATSAPP_MANAGER_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-medium text-accent-2 underline-offset-2 hover:underline"
            >
              Check it in WhatsApp Manager
              <ExternalLink className="size-3.5" aria-hidden="true" />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          </p>
        </>
      )}
    </section>
  )
}
