import { ChevronDown } from 'lucide-react'
import { useEffect, useId, useRef, type FormEvent } from 'react'
import { Button, Field, Input } from '../../../components/app'
import { cn } from '../../../lib/cn'
import { Notice } from '../settings/ui/Notice'
import { formatPlanPrice, gstSuffix } from './money'
import type { PromoCodePlanQuote } from './promoCodes'
import type { PromoCode } from './usePromoCode'

/**
 * "Have a promo code?" on the plans page. Stays mounted while a code can't be used with the selected
 * interval or payment mode, so it can say why and so live announcements work.
 */
export function PromoCodeControl({ promo, busy }: { promo: PromoCode; busy: boolean }) {
  const { applied, active, offered, open, focus } = promo
  const formId = useId()
  const inputRef = useRef<HTMLInputElement>(null)
  const removeRef = useRef<HTMLButtonElement>(null)
  const toggleRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (focus?.target === 'input') inputRef.current?.focus()
    if (focus?.target === 'remove') removeRef.current?.focus()
    if (focus?.target === 'toggle') toggleRef.current?.focus()
  }, [focus])

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    promo.apply()
  }

  const code = applied && <span className="break-all font-mono">{applied.code}</span>

  return (
    <>
      <div role="status">
        {applied &&
          (active ? (
            <Notice
              className="mt-3"
              tone="success"
              title={<>Code {code} applied</>}
              action={
                <Button
                  ref={removeRef}
                  variant="secondary"
                  size="sm"
                  disabled={busy}
                  aria-label={`Remove promo code ${applied.code}`}
                  onClick={promo.remove}
                >
                  Remove
                </Button>
              }
            >
              {applied.percent_off}% off one month. After that you pay the full price.
            </Notice>
          ) : (
            <Notice className="mt-3" title={<>Code {code} isn&apos;t used here</>}>
              It only works when you pay once for a month, so the prices below are full prices. Choose Monthly and Pay once to use it.
            </Notice>
          ))}
      </div>

      {offered && !applied && (
        <div className="mt-1">
          <button
            ref={toggleRef}
            type="button"
            aria-expanded={open}
            aria-controls={open ? formId : undefined}
            disabled={promo.checking}
            onClick={promo.toggle}
            className="inline-flex min-h-11 items-center gap-1.5 text-sm font-medium text-accent-2 underline-offset-4 hover:underline"
          >
            Have a promo code?
            <ChevronDown className={cn('size-4 transition-transform', open && 'rotate-180')} aria-hidden="true" />
          </button>
          {open && (
            <form id={formId} onSubmit={onSubmit} noValidate className="max-w-md">
              <Field
                label="Promo code"
                hint="For a new customer's first month, paid once."
                error={promo.error && <span role="alert">{promo.error}</span>}
              >
                <div className="flex gap-2">
                  <Input
                    ref={inputRef}
                    className="min-h-11 min-w-0 font-mono uppercase"
                    autoComplete="off"
                    autoCapitalize="characters"
                    autoCorrect="off"
                    spellCheck={false}
                    enterKeyHint="go"
                    value={promo.draft}
                    readOnly={promo.checking}
                    onChange={(event) => promo.setDraft(event.target.value)}
                  />
                  <Button type="submit" variant="secondary" size="lg" loading={promo.checking} disabled={busy}>
                    Apply
                  </Button>
                </div>
              </Field>
            </form>
          )}
        </div>
      )}
    </>
  )
}

/** A plan card's price with a code: the full price, this month's price, and what the next month costs. */
export function PromoPrice({ quote, gstRate }: { quote: PromoCodePlanQuote; gstRate: number }) {
  const full = formatPlanPrice(quote.list_price_paise)
  return (
    <>
      <p className="mt-4">
        <span className="sr-only">Was </span>
        <s className="mr-2 text-lg text-muted">{full}</s>
        <span className="sr-only">, now </span>
        <span className="font-display text-3xl font-semibold tracking-[-0.02em] text-ink">{formatPlanPrice(quote.price_paise)}</span>
        <span className="text-sm text-muted"> for one month</span>
      </p>
      {gstRate > 0 && (
        <p className="text-[13px] text-muted">
          + {gstRate}% GST · {formatPlanPrice(quote.amount_paise)} to pay now
        </p>
      )}
      <p className="text-[13px] text-ink-2">
        Then {full}
        {gstSuffix(gstRate)} a month from the next payment
      </p>
    </>
  )
}
