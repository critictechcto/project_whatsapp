import { useId, useState, type ReactNode } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { Reveal } from '../../components/ui/Reveal'
import { metaFees, plans, site } from '../../config/site'
import { cn } from '../../lib/cn'
import { formatINR, formatNumber } from '../../lib/format'
import {
  DEFAULT_MARKUP_PERCENT,
  DEFAULT_STORE_ADD_ON,
  estimateCost,
  hasEngage,
  hasStore,
  MAX_MARKUP_PERCENT,
  planPerMonth,
  TYPICAL_PLAN_PER_MONTH,
  type MessageCategory,
} from '../landing/lib/costEstimate'
import { usePublicPrices, type MetaRates, type PublicPrices } from '../landing/lib/pricing'
import { formatAsOf, formatRate } from './format'

type Billing = 'monthly' | 'annual'

const categoryLabels: Record<MessageCategory, string> = {
  marketing: 'Marketing messages',
  utility: 'Utility messages',
  authentication: 'Authentication messages',
  service: 'Service replies',
}

/** Example monthly volumes the estimate opens with; visitors change them to their own. */
const startingCounts: Record<MessageCategory, string> = {
  marketing: '2000',
  utility: '1000',
  authentication: '0',
  service: '1500',
}

const digitsOnly = (value: string) => value.replace(/\D/g, '').slice(0, 7)
const toCount = (value: string) => (value === '' ? 0 : Number(value))

const choice =
  'min-h-11 rounded-md px-3 text-[14px] font-medium transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-accent'

function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: Array<{ value: T; label: string }>
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="grid auto-cols-fr grid-flow-col gap-1 rounded-lg border border-line bg-paper p-1">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(choice, value === option.value ? 'bg-ink text-paper' : 'text-muted hover:text-ink')}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

function NumberField({
  label,
  value,
  onChange,
  prefix,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  prefix?: string
}) {
  const id = useId()
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="block text-[13px] font-medium leading-snug">
        {label}
      </label>
      <div className="mt-1.5 flex min-h-11 items-center rounded-lg border border-line bg-paper focus-within:border-ink">
        {prefix && (
          <span aria-hidden="true" className="pl-3 text-[15px] text-muted">
            {prefix}
          </span>
        )}
        <input
          id={id}
          type="text"
          inputMode="numeric"
          pattern="[0-9]*"
          autoComplete="off"
          value={value}
          onChange={(event) => onChange(digitsOnly(event.target.value))}
          className="min-h-11 w-full min-w-0 rounded-lg bg-transparent px-3 font-mono text-[15px] tabular-nums outline-none"
        />
      </div>
    </div>
  )
}

/**
 * A titled block. From md up the title is plain text and the content always shows; below md the title
 * is a disclosure button, so the section stays short on phones.
 */
function PhoneDisclosure({ title, children, className }: { title: string; children: ReactNode; className?: string }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <div className={className}>
      <h3 className="md:hidden">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((current) => !current)}
          className="flex min-h-11 w-full items-center justify-between gap-4 text-left text-[15px] font-semibold focus-visible:outline-2 focus-visible:outline-accent"
        >
          {title}
          <ChevronDown aria-hidden="true" className={cn('size-5 shrink-0 text-muted transition-transform', open && 'rotate-180')} />
        </button>
      </h3>
      <h3 className="text-[15px] font-semibold max-md:hidden">{title}</h3>
      <div id={id} className={cn('md:mt-3', !open && 'max-md:hidden')}>
        {children}
      </div>
    </div>
  )
}

/** What a plan includes here, next to what is often charged extra elsewhere. Generic on purpose. */
function includedItems(features: string[]) {
  return [
    { item: '0% markup on Meta’s message charges', elsewhere: 'A markup on every message', show: true },
    { item: 'No wallet top-ups or per-message fees', elsewhere: 'A prepaid wallet to keep topped up', show: true },
    { item: 'Store, cart, cash on delivery and payment links', elsewhere: 'Often a paid add-on', show: hasStore(features) },
    { item: 'Bookings with advance payment', elsewhere: 'Often a paid add-on', show: hasStore(features) },
    { item: 'Campaigns and keyword automations', elsewhere: 'Often on higher plans', show: hasEngage(features) },
    { item: 'Unlimited contacts', elsewhere: 'Often capped by plan', show: true },
    { item: 'Shared team inbox', elsewhere: 'Often limited by plan', show: true },
  ].filter((row) => row.show)
}

function Calculator({ prices, rates, className }: { prices: PublicPrices; rates: MetaRates; className?: string }) {
  const available = plans.filter((plan) => prices.byPlan[plan.id])
  const recommended = available.find((plan) => plan.recommended) ?? available[0]
  const [planId, setPlanId] = useState(recommended.id)
  const [billing, setBilling] = useState<Billing>('monthly')
  const [counts, setCounts] = useState(startingCounts)
  const [numbersInput, setNumbersInput] = useState<string | null>(null)
  const [markup, setMarkup] = useState(DEFAULT_MARKUP_PERCENT)
  const [addOnInput, setAddOnInput] = useState(String(DEFAULT_STORE_ADD_ON))
  const [typicalPlanInput, setTypicalPlanInput] = useState(String(TYPICAL_PLAN_PER_MONTH))
  const markupId = useId()

  const plan = available.find((candidate) => candidate.id === planId) ?? recommended
  const planPrices = prices.byPlan[plan.id]
  const store = hasStore(planPrices.features)
  // The numbers field follows the plan's included numbers until the visitor types their own.
  const numbers = numbersInput ?? String(planPrices.numbers ?? 1)
  const perMonth = planPerMonth(planPrices, billing)
  const estimate =
    perMonth === null
      ? null
      : estimateCost({
          planPerMonth: perMonth,
          counts: {
            marketing: toCount(counts.marketing),
            utility: toCount(counts.utility),
            authentication: toCount(counts.authentication),
            service: toCount(counts.service),
          },
          numbers: toCount(numbers),
          rates,
          typicalPlanPerMonth: toCount(typicalPlanInput),
          markupPercent: markup,
          storeAddOn: store ? toCount(addOnInput) : 0,
        })

  return (
    <Reveal className={cn('rounded-xl border border-line bg-card p-5 md:p-8', className)}>
      <div className="grid gap-8 lg:grid-cols-12 lg:gap-10">
        <div className="space-y-5 lg:col-span-5">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-1">
            <Segmented
              label="Plan"
              value={plan.id}
              onChange={(id) => {
                setPlanId(id)
                setNumbersInput(null)
              }}
              options={available.map((option) => ({ value: option.id, label: option.name }))}
            />
            <Segmented
              label="Billing period"
              value={billing}
              onChange={setBilling}
              options={[
                { value: 'monthly', label: 'Monthly' },
                { value: 'annual', label: 'Annual' },
              ]}
            />
          </div>

          <fieldset>
            <legend className="text-[15px] font-semibold">Your messages each month</legend>
            <div className="mt-3 grid grid-cols-2 gap-3">
              {(Object.keys(categoryLabels) as MessageCategory[]).map((category) => (
                <NumberField
                  key={category}
                  label={categoryLabels[category]}
                  value={counts[category]}
                  onChange={(value) => setCounts((current) => ({ ...current, [category]: value }))}
                />
              ))}
              <NumberField label="WhatsApp numbers" value={numbers} onChange={setNumbersInput} />
            </div>
          </fieldset>

          <fieldset>
            <legend className="text-[15px] font-semibold">A typical provider, on average</legend>
            <p className="mt-1 text-[13px] leading-snug text-muted">
              Averages of public prices from popular Indian WhatsApp API providers. Change them to compare a quote you have.
            </p>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-1">
              <NumberField
                label="Plan price, per month"
                prefix="₹"
                value={typicalPlanInput}
                onChange={setTypicalPlanInput}
              />
              <div>
                <div className="flex items-baseline justify-between gap-3 text-[13px] font-medium">
                  <label htmlFor={markupId}>Markup on Meta’s rates</label>
                  <output htmlFor={markupId} className="font-mono text-[14px] tabular-nums">
                    {markup}%
                  </output>
                </div>
                <input
                  id={markupId}
                  type="range"
                  min={0}
                  max={MAX_MARKUP_PERCENT}
                  step={1}
                  value={markup}
                  aria-valuetext={`${markup}%`}
                  onChange={(event) => setMarkup(Number(event.target.value))}
                  className="mt-1 h-11 w-full cursor-pointer accent-ink"
                />
              </div>
              {store && (
                <NumberField
                  label="Store or chatbot add-on, per month"
                  prefix="₹"
                  value={addOnInput}
                  onChange={setAddOnInput}
                />
              )}
            </div>
          </fieldset>
        </div>

        <div className="min-w-0 lg:col-span-7">
          {estimate === null ? (
            <p className="rounded-lg border border-line bg-paper p-5 text-[15px] text-muted">
              {plan.name} can’t be bought with {billing} billing right now. Try the other billing period.
            </p>
          ) : (
            <>
              <div aria-live="polite" className="rounded-lg bg-ink p-5 text-paper md:p-6">
                {estimate.savingPerMonth > 0 ? (
                  <>
                    <p className="font-display text-[1.6rem] font-semibold leading-tight tracking-[-0.02em] md:text-[2rem]">
                      You save about {formatINR(estimate.savingPerMonth)} a month
                    </p>
                    <p className="mt-1.5 text-[14.5px] text-paper/75">
                      {formatINR(estimate.savingPerYear)} a year, {estimate.savingPercent}% less than a typical provider on
                      average.
                    </p>
                  </>
                ) : (
                  <>
                    <p className="font-display text-[1.6rem] font-semibold leading-tight tracking-[-0.02em] md:text-[2rem]">
                      About {formatINR(estimate.total)} a month in total
                    </p>
                    <p className="mt-1.5 text-[14.5px] text-paper/75">
                      With these assumptions the two totals are the same.
                    </p>
                  </>
                )}
              </div>

              <table className="mt-5 w-full table-fixed border-collapse text-[14px]">
                <caption className="sr-only">Estimated monthly cost, before GST</caption>
                <thead>
                  <tr className="border-b border-line text-left align-bottom text-[13px] text-muted">
                    <th scope="col" className="w-[40%] pb-2 font-medium">
                      <span className="sr-only">Cost</span>
                    </th>
                    <th scope="col" className="pb-2 pl-2 text-right font-semibold text-ink">
                      {site.name}
                    </th>
                    <th scope="col" className="pb-2 pl-2 text-right font-medium">
                      Typical provider <span className="whitespace-nowrap">(average)</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="tabular-nums">
                  <tr className="border-b border-line-2">
                    <th scope="row" className="py-2.5 text-left font-normal text-muted">
                      Plan
                      <span className="block text-[12px]">
                        {site.name} {plan.name}
                        {billing === 'annual' ? ', billed yearly' : ''}
                      </span>
                    </th>
                    <td className="py-2.5 pl-2 text-right">{formatINR(estimate.planPerMonth)}</td>
                    <td className="py-2.5 pl-2 text-right text-muted">{formatINR(estimate.typical.plan)}</td>
                  </tr>
                  <tr className="border-b border-line-2">
                    <th scope="row" className="py-2.5 text-left font-normal text-muted">
                      Meta’s message charges
                    </th>
                    <td className="py-2.5 pl-2 text-right">
                      {formatINR(estimate.metaAtCost)}
                      <span className="block text-[12px] text-muted">at cost</span>
                    </td>
                    <td className="py-2.5 pl-2 text-right text-muted">
                      {formatINR(estimate.typical.meta)}
                      <span className="block text-[12px]">+{markup}% markup</span>
                    </td>
                  </tr>
                  {store && (
                    <tr className="border-b border-line-2">
                      <th scope="row" className="py-2.5 text-left font-normal text-muted">
                        Store or chatbot
                      </th>
                      <td className="py-2.5 pl-2 text-right">
                        {formatINR(0)}
                        <span className="block text-[12px] text-muted">included</span>
                      </td>
                      <td className="py-2.5 pl-2 text-right text-muted">
                        {formatINR(estimate.typical.storeAddOn)}
                        <span className="block text-[12px]">add-on</span>
                      </td>
                    </tr>
                  )}
                  <tr>
                    <th scope="row" className="pt-3 text-left font-semibold">
                      Total a month
                    </th>
                    <td data-testid="cost-total" className="pt-3 pl-2 text-right text-[16px] font-semibold">
                      {formatINR(estimate.total)}
                    </td>
                    <td data-testid="cost-typical-total" className="pt-3 pl-2 text-right text-[16px] font-medium text-muted">
                      {formatINR(estimate.typical.total)}
                    </td>
                  </tr>
                </tbody>
              </table>

              <PhoneDisclosure title="Meta’s charges, line by line" className="mt-6 border-t border-line pt-4">
                <ul className="space-y-1.5 text-[13.5px] text-muted">
                  {estimate.lines.map((line) => (
                    <li key={line.category} className="flex flex-wrap justify-between gap-x-3">
                      <span>
                        {categoryLabels[line.category]}:{' '}
                        {line.category === 'service'
                          ? `${formatNumber(line.count)}, first ${formatNumber(estimate.freeServiceReplies)} free, so ${formatNumber(line.charged)} × ${formatRate(line.rate)}`
                          : `${formatNumber(line.charged)} × ${formatRate(line.rate)}`}
                      </span>
                      <span className="tabular-nums text-ink">{formatINR(line.cost)}</span>
                    </li>
                  ))}
                </ul>
              </PhoneDisclosure>
            </>
          )}

          <p className="mt-5 text-[12.5px] leading-relaxed text-muted">
            Estimate, before GST. Meta’s rates for India as of {formatAsOf(rates.asOf)}, under Meta’s current pricing;{' '}
            {metaFees.ratesChange} Meta bills its charges to your own WhatsApp Business Account. The typical-provider
            column uses averages of the entry-plan prices, markups on Meta’s rates and add-on prices that popular Indian
            WhatsApp API providers publish, checked in November 2026; it is not a quote from any provider, and a provider’s
            plan may include different features.
          </p>
        </div>
      </div>

      <PhoneDisclosure title={`What’s included with ${plan.name}`} className="mt-8 border-t border-line pt-4 md:pt-6">
        <table className="w-full border-collapse text-[14px]">
          <caption className="sr-only">
            Included with the {site.name} {plan.name} plan, and what is often extra elsewhere
          </caption>
          <thead>
            <tr className="border-b border-line text-left text-[13px] text-muted">
              <th scope="col" className="pb-2 pr-3 font-medium">
                Included with {site.name}
              </th>
              <th scope="col" className="pb-2 font-medium">
                Often extra elsewhere
              </th>
            </tr>
          </thead>
          <tbody>
            {includedItems(planPrices.features).map((row) => (
              <tr key={row.item} className="border-b border-line-2 last:border-0">
                <td className="py-2.5 pr-3 align-top">
                  <span className="flex gap-2">
                    <Check aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent-2" />
                    {row.item}
                  </span>
                </td>
                <td className="py-2.5 align-top text-muted">{row.elsewhere}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneDisclosure>
    </Reveal>
  )
}

/** Stands in for the estimate until prices and Meta's rates arrive (and when they can't be loaded). */
function EstimatePlaceholder({ unavailable, className }: { unavailable: boolean; className?: string }) {
  return (
    <div
      data-testid="cost-estimate-placeholder"
      className={cn('rounded-xl border border-dashed border-line bg-card p-6 md:p-8', className)}
    >
      <p className="text-[15px] font-medium">
        {unavailable
          ? 'The estimate needs current plan prices and Meta’s rates.'
          : 'Loading current plan prices and Meta’s rates…'}
      </p>
      <p className="mt-1.5 max-w-2xl text-[14px] leading-relaxed text-muted">
        {unavailable
          ? 'They couldn’t be loaded here. You’ll see plan prices after sign-up.'
          : `Your estimate will show your ${site.name} plan plus Meta’s charges at cost, next to what a typical provider charges on average.`}
      </p>
    </div>
  )
}

/**
 * The calculator, or its placeholder until prices and Meta's rates arrive. Shares the pricing
 * section's request; the prerendered page shows the placeholder.
 */
export function CostCalculator({ className }: { className?: string }) {
  const pricing = usePublicPrices()
  const prices = pricing.status === 'ready' ? pricing.prices : null
  const rates = prices?.metaRates ?? null
  const hasPlans = prices !== null && plans.some((plan) => prices.byPlan[plan.id])
  return prices && rates && hasPlans ? (
    <Calculator prices={prices} rates={rates} className={className} />
  ) : (
    <EstimatePlaceholder unavailable={pricing.status === 'unavailable'} className={className} />
  )
}
