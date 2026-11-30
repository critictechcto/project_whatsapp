const rateFormat = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 4 })

/** A Meta rate in rupees, e.g. ₹0.8631. */
export const formatRate = (rate: number) => `₹${rateFormat.format(rate)}`

/** "2026-10-01" → "1 October 2026" (read as a calendar date, so no time zone can shift it). */
export function formatAsOf(iso: string) {
  const [year, month, day] = iso.split('-').map(Number)
  return new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
    new Date(Date.UTC(year, month - 1, day)),
  )
}
