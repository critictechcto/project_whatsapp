import type { ReactNode } from 'react'
import { Button } from '../../components/ui/Button'
import { Container } from '../../components/ui/Container'
import { metaFees, sectionHref, site } from '../../config/site'
import { CostCalculator } from './CostCalculator'
import { formatAsOf, formatRate } from './format'
import { Footer } from '../landing/sections/Footer'
import { Navbar } from '../landing/sections/Navbar'
import { usePublicPrices, type MetaRates } from '../landing/lib/pricing'
import { TRIAL_CTA, trialOfPlan } from '../landing/lib/trialCopy'
import { useDocumentMeta } from '../site-pages/useDocumentMeta'
import { pricingCalculatorFaq, pricingCalculatorMeta, pricingCalculatorPath } from './content'

/*
 * The standalone WhatsApp API pricing calculator, a page people find through search. It is prerendered
 * (scripts/prerender.mjs) with its own title, description, canonical link and structured data, and
 * hydrated by main.tsx, so it follows the landing page rules: nothing browser-specific during render.
 * Plan prices and Meta's rates arrive after hydration, as on the landing page.
 */

type Category = { id: keyof Omit<MetaRates, 'freeServicePerNumber' | 'asOf'>; name: string; use: string; example: string }

const categories: Category[] = [
  {
    id: 'marketing',
    name: 'Marketing',
    use: 'Offers, announcements, new arrivals, reminders to come back',
    example: '“Diwali sale: 20% off sweets boxes till Sunday”',
  },
  {
    id: 'utility',
    name: 'Utility',
    use: 'Updates about something the customer did: orders, bookings, payments, delivery',
    example: '“Your order #1042 has shipped”',
  },
  {
    id: 'authentication',
    name: 'Authentication',
    use: 'One-time passwords for login or verification',
    example: '“123456 is your verification code”',
  },
  {
    id: 'service',
    name: 'Service',
    use: 'Your replies when a customer has messaged you, inside the 24-hour customer service window',
    example: '“Yes, the blue kurta is available in size M”',
  },
]

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="border-t border-line py-14 md:py-20">
      <Container>
        <div className="max-w-[46rem]">
          <h2
            id={`${id}-title`}
            className="font-display text-[1.75rem] font-semibold leading-tight tracking-[-0.025em] text-balance md:text-[2.2rem]"
          >
            {title}
          </h2>
          <div className="mt-5 space-y-4 text-[16px] leading-relaxed text-ink/85">{children}</div>
        </div>
      </Container>
    </section>
  )
}

function RateCell({ rates, id }: { rates: MetaRates | null; id: Category['id'] }) {
  if (!rates) return <span className="text-muted">Loading…</span>
  if (id === 'service') {
    return (
      <>
        First {rates.freeServicePerNumber.toLocaleString('en-IN')} free per number each month, then {formatRate(rates.service)}
      </>
    )
  }
  return <>{formatRate(rates[id])} per message</>
}

/** The closing pitch; the trial's price and days arrive with the page's one prices request, after hydration. */
function TrialLine() {
  const pricing = usePublicPrices()
  const trial = pricing.status === 'ready' ? pricing.prices.trial : null
  const gstRate = pricing.status === 'ready' ? pricing.prices.gstRatePercent : site.gstRate
  return (
    <p data-testid="calculator-trial" className="text-[16px] leading-relaxed text-muted">
      {site.name} uses the official WhatsApp Business Platform. Connect your number in minutes and start with{' '}
      {trialOfPlan(trial, gstRate)}, with no automatic charge after it.
    </p>
  )
}

function RatesTable() {
  const pricing = usePublicPrices()
  const rates = pricing.status === 'ready' ? pricing.prices.metaRates : null
  const unavailable = pricing.status === 'unavailable' || (pricing.status === 'ready' && !rates)
  return (
    <>
      <div className="-mx-4 overflow-x-auto px-4">
        <table className="w-full min-w-[34rem] border-collapse text-left text-[14.5px]">
          <caption className="sr-only">WhatsApp Business API message categories and Meta’s rates for India</caption>
          <thead>
            <tr className="border-b border-line text-[13px] text-muted">
              <th scope="col" className="pb-2 pr-3 font-medium">
                Category
              </th>
              <th scope="col" className="pb-2 pr-3 font-medium">
                Used for
              </th>
              <th scope="col" className="pb-2 font-medium">
                Meta’s rate in India
              </th>
            </tr>
          </thead>
          <tbody>
            {categories.map((category) => (
              <tr key={category.id} className="border-b border-line-2 align-top last:border-0">
                <th scope="row" className="py-3 pr-3 font-semibold">
                  {category.name}
                </th>
                <td className="py-3 pr-3">
                  {category.use}
                  <span className="mt-1 block text-[13px] text-muted">{category.example}</span>
                </td>
                <td className="py-3 tabular-nums">
                  {unavailable ? <span className="text-muted">See WhatsApp Manager</span> : <RateCell rates={rates} id={category.id} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[13px] text-muted">
        {rates
          ? `Meta’s rates for India as of ${formatAsOf(rates.asOf)}, before GST, under Meta’s current pricing. `
          : 'Rates before GST, under Meta’s current pricing. '}
        {metaFees.ratesChange}
      </p>
    </>
  )
}

export function PricingCalculatorPage() {
  useDocumentMeta(pricingCalculatorMeta.title, pricingCalculatorMeta.description, false, pricingCalculatorPath)

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-ink focus:px-4 focus:py-2 focus:text-paper"
      >
        Skip to content
      </a>
      <Navbar />
      <main id="main">
        <Container className="pb-14 pt-14 md:pb-20 md:pt-20">
          <div className="max-w-[46rem]">
            <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-muted">Free tool · India</p>
            <h1 className="mt-5 font-display text-[2.3rem] font-semibold leading-[1.05] tracking-[-0.03em] text-balance md:text-[3.1rem]">
              WhatsApp Business API pricing calculator
            </h1>
            <p className="mt-5 text-[17px] leading-relaxed text-muted text-pretty">
              See what WhatsApp messaging will cost your business each month: Meta’s charge for every marketing, utility,
              authentication and service message, plus a {site.name} plan. Change the numbers to match your business.
            </p>
          </div>
          <CostCalculator className="mt-10 md:mt-12" />
        </Container>

        <Section id="how-pricing-works" title="How WhatsApp Business API pricing works in India">
          <p>
            Meta charges for each delivered template message, at a rate that depends on the message’s category. A template
            is a message you write in advance and Meta approves; you need one to start a conversation or to message
            someone more than 24 hours after they last wrote to you.
          </p>
          <p>{metaFees.serviceWindow}</p>
          <p>
            {metaFees.billedByMeta} On top of Meta’s charges you pay your WhatsApp provider for its software: the inbox,
            campaigns, automations or store. Some providers also add a markup on every message or ask you to keep a
            prepaid wallet topped up. {metaFees.promise}
          </p>
        </Section>

        <Section id="message-categories" title="Message categories and Meta’s rates">
          <p>
            Every template has a category. You choose it when you submit the template, and Meta reviews it and may change
            it if the content doesn’t match.
          </p>
          <RatesTable />
        </Section>

        <Section id="estimate-your-volume" title="How to estimate your messages">
          <ul className="list-disc space-y-2 pl-5">
            <li>
              <strong className="font-semibold">Marketing:</strong> the number of people on each campaign list, times the
              campaigns you send in a month. Send only to customers who agreed to hear from you.
            </li>
            <li>
              <strong className="font-semibold">Utility:</strong> orders or bookings a month, times the updates you send for
              each (confirmation, dispatch, delivery, reminder).
            </li>
            <li>
              <strong className="font-semibold">Authentication:</strong> logins or sign-ups that need a one-time password.
            </li>
            <li>
              <strong className="font-semibold">Service:</strong> your replies to customers who write to you.
            </li>
          </ul>
        </Section>

        <Section id="lower-your-cost" title="Ways to keep your WhatsApp bill down">
          <ul className="list-disc space-y-2 pl-5">
            <li>Reply quickly: answering inside the 24-hour customer service window needs no template.</li>
            <li>Use utility templates for genuine order, booking and payment updates, and keep promotions in marketing ones.</li>
            <li>Send campaigns to opted-in, relevant groups rather than your whole list: fewer messages, fewer blocks.</li>
            <li>Check whether a provider adds a markup or wallet fee to Meta’s rates before you compare plan prices.</li>
          </ul>
        </Section>

        <Section id="faq" title="Questions about WhatsApp API pricing">
          <dl className="space-y-6">
            {pricingCalculatorFaq.map((item) => (
              <div key={item.question}>
                <dt className="text-[17px] font-semibold text-ink">{item.question}</dt>
                <dd className="mt-1.5">{item.answer}</dd>
              </div>
            ))}
          </dl>
        </Section>

        <section className="border-t border-line bg-paper-2/60 py-14 md:py-20">
          <Container>
            <div className="flex max-w-[46rem] flex-col gap-5">
              <h2 className="font-display text-[1.75rem] font-semibold leading-tight tracking-[-0.025em] md:text-[2.2rem]">
                Send WhatsApp messages at Meta’s own rates
              </h2>
              <TrialLine />
              <div className="flex flex-wrap gap-3">
                <Button href={site.links.signup} size="lg">
                  {TRIAL_CTA}
                </Button>
                <Button href={sectionHref('pricing')} variant="secondary" size="lg">
                  See plans
                </Button>
              </div>
            </div>
          </Container>
        </section>
      </main>
      <Footer />
    </>
  )
}

export default PricingCalculatorPage
