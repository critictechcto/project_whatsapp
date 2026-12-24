import { useEffect, useRef, useState } from 'react'
import { ArrowRight, Check } from 'lucide-react'
import { Button } from '../../../components/ui/Button'
import { Container } from '../../../components/ui/Container'
import { MagneticButton } from '../../../components/ui/MagneticButton'
import { Reveal } from '../../../components/ui/Reveal'
import { SectionHeader } from '../../../components/ui/SectionHeader'
import { SnapPager } from '../../../components/ui/SnapPager'
import { useSnapRow } from '../../../components/ui/useSnapRow'
import { TiltCard } from '../../../components/ui/TiltCard'
import { metaFees, plans, site } from '../../../config/site'
import { cn } from '../../../lib/cn'
import { formatINR, formatNumber } from '../../../lib/format'
import { prefersReducedMotion } from '../../../lib/motion'
import { annualSavingPercent, usePublicPrices, type TrialTerms } from '../lib/pricing'
import { annualPlanNote, monthlyPlanNote, TRIAL_CTA, trialPlanName, trialSteps } from '../lib/trialCopy'
import { useOnScreen } from '../lib/useOnScreen'
import './Pricing.css'

type Billing = 'monthly' | 'annual'

/**
 * Rolls a number from whatever it currently shows to `target` with an ease-out curve and always lands
 * exactly on `target`. It starts on `target` (no roll on first render); reduced motion jumps straight there.
 */
function useRolledNumber(target: number, duration = 700) {
  const [value, setValue] = useState(target)
  const shownRef = useRef(target)

  useEffect(() => {
    const from = shownRef.current
    if (from === target) return
    if (prefersReducedMotion()) {
      shownRef.current = target
      setValue(target)
      return
    }

    let frame = 0
    let startedAt: number | null = null
    const tick = (now: number) => {
      startedAt ??= now
      const progress = Math.min((now - startedAt) / duration, 1)
      const next = progress === 1 ? target : Math.round(from + (target - from) * (1 - Math.pow(1 - progress, 3)))
      shownRef.current = next
      setValue(next)
      if (progress < 1) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [target, duration])

  return value
}

/**
 * The visible figure rolls; screen readers get only the settled price. Digits use tabular figures so the
 * width holds still while rolling, but the rupee sign and commas stay proportional: in the display face
 * tabular figures widen the comma to a full digit ("₹2 , 083").
 */
function PlanPrice({ amount }: { amount: number }) {
  const shown = useRolledNumber(amount)
  const runs = formatINR(shown).match(/\d+|\D+/g) ?? []

  return (
    <>
      <span
        aria-hidden="true"
        data-testid="plan-price"
        data-rolling={shown !== amount}
        className="pricing-amount font-display text-[2.7rem] font-semibold leading-none tracking-[-0.035em]"
      >
        {runs.map((run, i) => (
          <span key={i} className={/\d/.test(run) ? 'tabular-nums' : undefined}>
            {run}
          </span>
        ))}
      </span>
      <span className="sr-only">{formatINR(amount)}</span>
    </>
  )
}

/**
 * Stands in for a price that hasn't arrived (or can't be shown): the rupee sign and a quiet bar at the
 * price's own size and line height, so the card keeps its height when the number replaces it. The note
 * under it says why; screen readers read that note.
 */
function PricePlaceholder() {
  return (
    <span
      aria-hidden="true"
      data-testid="plan-price-placeholder"
      className="pricing-amount font-display text-[2.7rem] font-semibold leading-none tracking-[-0.035em] text-muted/70"
    >
      ₹<span className="ml-1 inline-block h-[0.6em] w-[2.4em] rounded-sm bg-line-2" />
    </span>
  )
}

const recommendedIndex = Math.max(
  0,
  plans.findIndex((plan) => plan.recommended),
)

const rateFormat = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const formatRate = (rate: number) => `₹${rateFormat.format(rate)}`

/**
 * How the paid trial leads to a plan. Numbers come from `public-plans.trial` after hydration; the
 * prerendered page (and a slow, failed or trial-less response) shows the same steps without them.
 */
function TrialTermsPanel({ trial, gstRate }: { trial: TrialTerms | null; gstRate: number }) {
  return (
    <Reveal className="mt-4 rounded-xl border border-line bg-card p-6 md:mt-5 md:p-7">
      <div data-testid="trial-terms">
        <h3 className="text-[18px] font-semibold">How the trial works</h3>
        <ol className="mt-5 grid gap-5 text-[14.5px] max-sm:gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {trialSteps(trial, gstRate).map((step, i) => (
            <li key={i} className="border-t border-line pt-4">
              <p aria-hidden="true" className="font-mono text-[12px] text-muted">
                {String(i + 1).padStart(2, '0')}
              </p>
              <p className="mt-1 font-medium">{step.title}</p>
              <p className="mt-1.5 leading-relaxed text-muted">{step.body}</p>
            </li>
          ))}
        </ol>
      </div>
    </Reveal>
  )
}

export function Pricing() {
  const [billing, setBilling] = useState<Billing>('annual')
  // Prices come from the API after hydration; the prerendered page shows placeholders.
  const pricing = usePublicPrices()
  const prices = pricing.status === 'ready' ? pricing.prices : null
  const gstRate = prices ? prices.gstRatePercent : site.gstRate
  const savePercent = prices ? annualSavingPercent(prices.byPlan) : null
  const metaRates = prices?.metaRates ?? null
  const trial = prices?.trial ?? null
  // On phones the plans are a swipe row that opens centred on the recommended plan (styles in Pricing.css).
  const {
    ref: listRef,
    index: shownPlan,
    goTo: showPlan,
  } = useSnapRow<HTMLUListElement>({ startAt: recommendedIndex })
  const listOnScreen = useOnScreen(listRef)

  return (
    <section id="pricing" className="border-t border-line bg-paper-2/50 py-16 md:py-28">
      <Container>
        <div className="flex flex-col justify-between gap-8 lg:flex-row lg:items-end">
          <SectionHeader
            index="09"
            eyebrow="Pricing"
            title={metaFees.headline}
            description={`${metaFees.promise} Start with a paid trial of ${trialPlanName}, with no automatic charge after it. Plans are paid by auto-pay. Prices are in INR${gstRate > 0 ? ` and exclude ${gstRate}% GST` : ', with no GST added'}.`}
          />
          <div
            role="group"
            aria-label="Billing period"
            className="relative grid shrink-0 grid-cols-2 self-stretch rounded-lg border border-line bg-card p-1 md:inline-grid md:self-start lg:self-auto"
          >
            <span
              aria-hidden="true"
              className={cn(
                'absolute inset-y-1 left-1 w-[calc(50%-0.25rem)] rounded-md bg-ink transition-transform duration-300 ease-soft',
                billing === 'annual' && 'translate-x-full',
              )}
            />
            {(['monthly', 'annual'] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={billing === option}
                onClick={() => setBilling(option)}
                className={cn(
                  'relative rounded-md px-4 py-2 text-[14px] font-medium transition-colors duration-300 touch:min-h-11 max-md:px-3 max-md:leading-tight',
                  billing === option ? 'text-paper' : 'text-muted hover:text-ink',
                )}
              >
                {option === 'monthly'
                  ? 'Monthly'
                  : savePercent
                    ? `Annual · Save ${savePercent}%`
                    : 'Annual'}
              </button>
            ))}
          </div>
        </div>

        <ul ref={listRef} className="pricing-plans mt-6 grid gap-5 md:mt-14 lg:grid-cols-3">
          {plans.map((plan, i) => {
            const planPrices = prices?.byPlan[plan.id]
            const annualTotal = planPrices?.annual ?? null
            const shownPrice =
              billing === 'monthly'
                ? (planPrices?.monthly ?? null)
                : annualTotal === null
                  ? null
                  : Math.round(annualTotal / 12)
            // Monthly: the discounted first month after the trial, then the full price. Annual: the
            // yearly charge, and that the first-month discount is for monthly plans.
            const note =
              shownPrice === null
                ? prices
                  ? `Not available with ${billing} billing`
                  : 'Price shown after sign-up'
                : billing === 'annual'
                  ? annualPlanNote(annualTotal!, trial)
                  : monthlyPlanNote(shownPrice, trial, gstRate)

            return (
              <Reveal as="li" key={plan.id} delay={i * 100} className="flex">
                {/* The recommended plan floats a little forward; the lift lives on its own layer so it
                    composes with the Reveal rise and the TiltCard tilt. */}
                <div
                  className={cn('flex w-full', plan.recommended && 'pricing-lift')}
                  data-on-screen={plan.recommended ? listOnScreen : undefined}
                >
                  <TiltCard
                    max={plan.recommended ? 4 : 3}
                    className={cn(
                      'flex w-full flex-col rounded-xl border bg-card p-6 md:p-7',
                      plan.recommended ? 'border-ink shadow-[0_24px_48px_-32px_rgba(16,39,31,0.45)]' : 'border-line',
                    )}
                  >
                    {plan.recommended && (
                      <span className="absolute -top-3 left-7 rounded bg-ink px-2 py-1 font-mono text-[10px] uppercase tracking-[0.12em] text-paper max-md:left-6 touch:text-[12px] touch:leading-none">
                        Recommended
                      </span>
                    )}
                    <h3 className="text-[18px] font-semibold">{plan.name}</h3>
                    <p className="mt-1.5 text-[14.5px] text-muted">{plan.blurb}</p>
                    <p className="mt-3 rounded-md bg-paper-2 px-3 py-2 text-[13px] leading-snug text-ink/80">
                      <span className="font-semibold text-ink">Best for:</span> {plan.bestFor}
                    </p>

                    <p className="mt-7 flex items-baseline gap-1.5">
                      {shownPrice === null ? <PricePlaceholder /> : <PlanPrice amount={shownPrice} />}
                      <span className="text-[14px] text-muted">/ month</span>
                    </p>
                    <p key={note} data-testid="plan-note" className="fade-up mt-2 min-h-15 text-[13px] leading-5 text-muted md:min-h-10">
                      {note}
                    </p>

                    {plan.recommended ? (
                      <MagneticButton
                        href={site.links.signup}
                        variant="primary"
                        max={6}
                        wrapperClassName="mt-7 flex"
                        className="w-full"
                      >
                        {TRIAL_CTA}
                      </MagneticButton>
                    ) : (
                      <Button href={site.links.signup} variant="secondary" className="mt-7 w-full">
                        {TRIAL_CTA}
                      </Button>
                    )}

                    <ul className="mt-7 space-y-1.5 border-t border-line pt-6 text-[14px] font-medium">
                      {plan.limits.map((limit) => (
                        <li key={limit}>{limit}</li>
                      ))}
                    </ul>
                    <ul className="mt-5 space-y-2.5 text-[14px] text-muted">
                      {plan.features.map((feature) => (
                        <li key={feature} className="flex gap-2.5">
                          <Check className="mt-0.5 size-4 shrink-0 text-accent-2" aria-hidden="true" />
                          {feature}
                        </li>
                      ))}
                    </ul>
                  </TiltCard>
                </div>
              </Reveal>
            )
          })}
        </ul>
        <SnapPager
          label="Show plan"
          labels={plans.map((plan) => plan.name)}
          showLabels
          index={shownPlan}
          onSelect={showPlan}
          className="md:hidden"
        />

        <TrialTermsPanel trial={trial} gstRate={gstRate} />

        <Reveal className="mt-4 flex flex-col justify-between gap-5 rounded-xl border border-line bg-card p-6 md:mt-5 md:flex-row md:items-center md:p-7">
          <div>
            <h3 className="text-[18px] font-semibold">Enterprise</h3>
            <p className="mt-1.5 max-w-2xl text-[14.5px] text-muted">
              Custom number and seat limits, dedicated onboarding, SLA, invoicing on purchase order and help with Meta
              business verification.
            </p>
          </div>
          <Button href={site.links.contactSales} variant="secondary" className="shrink-0">
            Talk to sales
            <ArrowRight className="size-4 transition-transform duration-300 group-hover:translate-x-0.5" aria-hidden="true" />
          </Button>
        </Reveal>

        <Reveal as="aside" className="mt-10 grid gap-8 border-t border-line pt-10 max-md:mt-8 max-md:gap-5 max-md:pt-8 md:grid-cols-12">
          <div className="md:col-span-4">
            <h3 className="font-display text-[1.55rem] font-semibold leading-[1.1] tracking-[-0.025em]">
              About Meta’s message charges
            </h3>
          </div>
          <dl className="grid gap-6 text-[14.5px] max-sm:gap-4 sm:grid-cols-3 md:col-span-8">
            <div>
              <dt className="font-medium">0% markup, no extra fees</dt>
              <dd className="mt-1.5 leading-relaxed text-muted">
                {metaFees.promise} {metaFees.howYouPay}
              </dd>
            </div>
            <div>
              <dt className="font-medium">Billed by Meta</dt>
              <dd className="mt-1.5 leading-relaxed text-muted">
                {metaFees.billedByMeta} Every campaign shows an estimate of Meta’s charges before you send.
              </dd>
            </div>
            <div>
              <dt className="font-medium">Meta’s current rates</dt>
              <dd className="mt-1.5 leading-relaxed text-muted">
                {metaRates
                  ? `For India, per message before GST: marketing ${formatRate(metaRates.marketing)}, utility ${formatRate(metaRates.utility)}, authentication ${formatRate(metaRates.authentication)}. Service replies: the first ${formatNumber(metaRates.freeServicePerNumber)} per number each month are free, then ${formatRate(metaRates.service)} each.`
                  : 'Meta charges template messages by category (marketing, utility, authentication).'}{' '}
                {metaRates ? metaFees.ratesChange : metaFees.serviceWindow}
              </dd>
            </div>
          </dl>
          <p className="md:col-span-12">
            <a
              href={site.links.pricingCalculator}
              className="inline-flex min-h-11 items-center gap-2 text-[15px] font-medium text-ink underline decoration-line underline-offset-4 hover:decoration-ink"
            >
              Estimate your monthly cost
              <ArrowRight className="size-4" aria-hidden="true" />
            </a>
          </p>
        </Reveal>
      </Container>
    </section>
  )
}
