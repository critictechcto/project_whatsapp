/** Month and copy helpers for the Meta charges estimate (`GET /api/v1/analytics/meta-spend/`). */
import type { SelectOption } from '../../../components/app'
import { todayIn } from './range'

/** How many months back the API allows (docs/contracts/analytics.md, "GET meta-spend/"). */
export const META_SPEND_MONTHS_BACK = 12

/** WhatsApp Manager, where the business adds or fixes the payment method Meta charges. */
export const WHATSAPP_MANAGER_URL = 'https://business.facebook.com/wa/manage/'

const monthFormat = new Intl.DateTimeFormat('en-IN', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const dayFormat = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

/** `YYYY-MM` of today in the workspace time zone. */
export function currentMonth(timeZone: string): string {
  return todayIn(timeZone).slice(0, 7)
}

function shift(month: string, back: number): string {
  const [year, monthIndex] = month.split('-').map(Number)
  const date = new Date(Date.UTC(year, monthIndex - 1 - back, 1))
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}`
}

/** "November 2026". */
export function monthLabel(month: string): string {
  const [year, monthIndex] = month.split('-').map(Number)
  return monthFormat.format(new Date(Date.UTC(year, monthIndex - 1, 1)))
}

/** The current month and the months the API still reports, newest first. */
export function monthOptions(current: string): SelectOption[] {
  return Array.from({ length: META_SPEND_MONTHS_BACK + 1 }, (_, back) => {
    const month = shift(current, back)
    return { value: month, label: back === 0 ? `${monthLabel(month)} (this month)` : monthLabel(month) }
  })
}

/** True when `month` is one of `monthOptions(current)`. */
export function isSelectableMonth(month: string | null, current: string): month is string {
  return Boolean(month) && monthOptions(current).some((option) => option.value === month)
}

/** A plain `YYYY-MM-DD` date as "1 Oct 2026", without shifting it through a time zone. */
export function formatPlainDate(date: string): string {
  const [year, month, day] = date.split('-').map(Number)
  if (!year || !month || !day) return date
  return dayFormat.format(new Date(Date.UTC(year, month - 1, day)))
}
