import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { api, unwrap } from '../../../api/client'
import type { BillingInterval } from './plans'
import { promoErrorText, promoRefusedText, type PromoCodePlanQuote, type PromoCodeQuote } from './promoCodes'
import type { PaymentMode } from './useCheckout'

type FocusTarget = 'input' | 'remove' | 'toggle'

type PromoCodeOptions = {
  /** Whether this workspace and user can use a code at all. */
  eligible: boolean
  interval: BillingInterval
  paymentMode: PaymentMode
  /** A code applied before the billing details detour, checked again on return. */
  restoreCode: string | null
}

/**
 * The plans page's promo code: what's typed, the quote once the server accepts it, and why it was
 * refused. Kept in memory only; amounts always come from the quote.
 */
export function usePromoCode({ eligible, interval, paymentMode, restoreCode }: PromoCodeOptions) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [quote, setQuote] = useState<PromoCodeQuote | null>(null)
  const [requesting, setRequesting] = useState(false)
  const [toRestore, setToRestore] = useState(restoreCode)
  // A new object each time, so the same target can be focused twice in a row.
  const [focus, setFocus] = useState<{ target: FocusTarget } | null>(null)
  const restoreStarted = useRef(false)

  const matches = interval === 'monthly' && paymentMode === 'one_time'
  const applied = eligible ? quote : null
  /** The prices on screen take the code into account. */
  const active = applied !== null && matches && applied.interval === interval && applied.payment_mode === paymentMode
  const checking = requesting || (eligible && toRestore !== null)

  function refuse(code: string, message: string) {
    setQuote(null)
    setDraft(code)
    setError(message)
    setOpen(true)
  }

  async function check(code: string, moveFocus: boolean) {
    try {
      const result = await unwrap(api.POST('/api/v1/billing/promo-codes/check/', { body: { code } }))
      setQuote(result)
      setDraft('')
      setError(null)
      setOpen(false)
      if (moveFocus) setFocus({ target: 'remove' })
    } catch (failure) {
      refuse(code, promoErrorText(failure))
      if (moveFocus) setFocus({ target: 'input' })
    } finally {
      setRequesting(false)
      setToRestore(null)
    }
  }

  const restore = useEffectEvent((code: string) => void check(code, false))
  useEffect(() => {
    if (!eligible || toRestore === null || restoreStarted.current) return
    restoreStarted.current = true
    restore(toRestore)
  }, [eligible, toRestore])

  return {
    open,
    draft,
    error,
    /** The accepted quote, also while another interval or payment mode is selected. */
    applied,
    active,
    /** The field can be offered: a code would work with the selected interval and payment mode. */
    offered: eligible && matches,
    checking,
    focus,

    setDraft(value: string) {
      setDraft(value)
      setError(null)
    },
    toggle() {
      setOpen(!open)
      setDraft('')
      setError(null)
      if (!open) setFocus({ target: 'input' })
    },
    apply() {
      if (checking) return
      const code = draft.trim()
      if (!code) {
        setError('Enter a promo code.')
        setFocus({ target: 'input' })
        return
      }
      setError(null)
      setRequesting(true)
      void check(code, true)
    },
    remove() {
      setQuote(null)
      setFocus({ target: 'toggle' })
    },
    /** Checkout turned the applied code down: back to full prices, with the reason by the field. */
    refusedAtCheckout(code: string, failure: unknown, planName: string) {
      refuse(code, promoRefusedText(failure, planName))
      setFocus({ target: 'input' })
    },
    /**
     * True when a typed code hasn't been applied, so choosing a plan would silently cost the full price.
     * The first press explains; the next one goes ahead.
     */
    stopForUnapplied(): boolean {
      if (!eligible || !matches || !open || error !== null || !draft.trim()) return false
      setError("This code isn't applied yet. Press Apply to use it, or choose the plan again to pay the full price.")
      setFocus({ target: 'input' })
      return true
    },
    /** The discounted prices of a plan, or null when it costs the full price. */
    quoteFor(planId: string): PromoCodePlanQuote | null {
      return active ? applied.plans.find((plan) => plan.plan_id === planId) ?? null : null
    },
  }
}

export type PromoCode = ReturnType<typeof usePromoCode>
