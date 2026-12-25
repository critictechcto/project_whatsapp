import { useSyncExternalStore, type ReactNode } from 'react'
import { Button } from '../../components/ui/Button'
import { Container } from '../../components/ui/Container'
import { helpHref, metaFees, site } from '../../config/site'
import { Footer } from '../landing/sections/Footer'
import { Navbar } from '../landing/sections/Navbar'
import { TRIAL_CTA, trialPlanName } from '../landing/lib/trialCopy'
import { useDocumentMeta } from '../site-pages/useDocumentMeta'
import {
  checklistItemCount,
  checklistSections,
  setupChecklistFaq,
  setupChecklistMeta,
  setupChecklistPath,
  type ChecklistSection,
} from './content'

/*
 * The WhatsApp Business API setup checklist: what a new customer needs from Meta and from their own
 * business. Prerendered (scripts/prerender.mjs) and hydrated by main.tsx like the pricing calculator,
 * so nothing browser-specific is read during render: saved ticks come from localStorage through
 * useSyncExternalStore, whose server snapshot (no ticks) is what the prerender and hydration use.
 */

/** Ticked item ids, kept in this browser only. */
const STORAGE_KEY = 'upchatz.setupChecklist'
const NONE: ReadonlySet<string> = new Set()
const listeners = new Set<() => void>()
let cached: { raw: string | null; ids: ReadonlySet<string> } = { raw: null, ids: NONE }
/** Ticks for this visit when the browser refuses storage (private browsing, full storage). */
let unsaved: ReadonlySet<string> | null = null

function parse(raw: string | null): ReadonlySet<string> {
  try {
    const saved: unknown = JSON.parse(raw ?? '[]')
    return new Set(Array.isArray(saved) ? saved.filter((id): id is string => typeof id === 'string') : [])
  } catch {
    return NONE
  }
}

function readRaw(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

/** Same set while the stored value is unchanged, as useSyncExternalStore requires. */
function getSnapshot(): ReadonlySet<string> {
  if (unsaved) return unsaved
  const raw = readRaw()
  if (raw !== cached.raw) cached = { raw, ids: parse(raw) }
  return cached.ids
}

/** The prerender and hydration render every box unticked; saved ticks appear right after. */
const getServerSnapshot = () => NONE

function subscribe(onChange: () => void) {
  listeners.add(onChange)
  // Ticks made in another tab.
  const onStorage = (event: StorageEvent) => {
    if (event.key === STORAGE_KEY) onChange()
  }
  window.addEventListener('storage', onStorage)
  return () => {
    listeners.delete(onChange)
    window.removeEventListener('storage', onStorage)
  }
}

function save(ids: ReadonlySet<string>) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([...ids]))
    unsaved = null
  } catch {
    unsaved = ids
  }
  listeners.forEach((listener) => listener())
}

function useSavedTicks() {
  const ticked = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot)
  const toggle = (id: string, checked: boolean) => {
    const next = new Set(getSnapshot())
    if (checked) next.add(id)
    else next.delete(id)
    save(next)
  }
  return { ticked, toggle, clear: () => save(new Set()) }
}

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

function ChecklistGroup({
  section,
  number,
  ticked,
  onToggle,
}: {
  section: ChecklistSection
  number: number
  ticked: ReadonlySet<string>
  onToggle: (id: string, checked: boolean) => void
}) {
  const done = section.items.filter((item) => ticked.has(item.id)).length
  return (
    <section id={section.id} aria-labelledby={`${section.id}-title`} className="border-t border-line pt-8">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2
          id={`${section.id}-title`}
          className="font-display text-[1.45rem] font-semibold leading-tight tracking-[-0.02em] md:text-[1.7rem]"
        >
          {number}. {section.title}
        </h2>
        <p className="font-mono text-[12px] uppercase tracking-[0.12em] text-muted">
          {section.badge} · {done}/{section.items.length}
        </p>
      </div>
      {section.intro && <p className="mt-3 text-[15.5px] leading-relaxed text-muted">{section.intro}</p>}
      <ul className="mt-5 divide-y divide-line-2 rounded-xl border border-line bg-card">
        {section.items.map((item) => {
          const inputId = `check-${item.id}`
          return (
            <li key={item.id}>
              <label htmlFor={inputId} className="flex min-h-11 cursor-pointer gap-3.5 px-4 py-4 md:px-5">
                <input
                  id={inputId}
                  type="checkbox"
                  checked={ticked.has(item.id)}
                  onChange={(event) => onToggle(item.id, event.target.checked)}
                  className="mt-0.5 size-5 shrink-0 cursor-pointer accent-accent"
                />
                <span>
                  <span className="block text-[16px] font-semibold text-ink">{item.title}</span>
                  <span className="mt-1 block text-[14.5px] leading-relaxed text-muted">{item.detail}</span>
                </span>
              </label>
              {/* Outside the label, so following the link never ticks the box. */}
              {item.guide && (
                <p className="-mt-2 pb-3 pl-[3.125rem] pr-4 md:pl-[3.375rem] md:pr-5">
                  <a
                    href={helpHref(item.guide)}
                    className="inline-flex min-h-11 items-center text-[14.5px] font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2 md:min-h-0"
                  >
                    Step-by-step guide
                    <span className="sr-only">: {item.title}</span>
                  </a>
                </p>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

export function SetupChecklistPage() {
  useDocumentMeta(setupChecklistMeta.title, setupChecklistMeta.description, false, setupChecklistPath)
  const { ticked, toggle, clear } = useSavedTicks()
  const done = checklistSections.reduce(
    (total, section) => total + section.items.filter((item) => ticked.has(item.id)).length,
    0,
  )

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
            <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-muted">Checklist · India</p>
            <h1 className="mt-5 font-display text-[2.3rem] font-semibold leading-[1.05] tracking-[-0.03em] text-balance md:text-[3.1rem]">
              WhatsApp Business API setup checklist
            </h1>
            <p className="mt-5 text-[17px] leading-relaxed text-muted text-pretty">
              Everything you need from Meta and from your own business before you send your first message with{' '}
              {site.name}. Tick each item as you go: your progress is saved in this browser only.
            </p>
            <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2">
              <p aria-live="polite" className="text-[15px] font-semibold">
                {done} of {checklistItemCount} done
              </p>
              {done > 0 && (
                <button
                  type="button"
                  onClick={clear}
                  className="min-h-11 text-[14px] text-muted underline underline-offset-[3px] hover:text-accent-2"
                >
                  Clear ticks
                </button>
              )}
            </div>
          </div>

          <div className="mt-10 max-w-[46rem] space-y-10 md:mt-12">
            {checklistSections.map((section, index) => (
              <ChecklistGroup key={section.id} section={section} number={index + 1} ticked={ticked} onToggle={toggle} />
            ))}
          </div>
        </Container>

        <Section id="costs" title={`Costs outside your ${site.name} plan`}>
          <ul className="list-disc space-y-2 pl-5">
            <li>
              <strong className="font-semibold">Meta’s message charges:</strong> per delivered template message, at Meta’s
              rates. {metaFees.serviceWindow} {metaFees.promise}
            </li>
            <li>
              <strong className="font-semibold">Payment gateway fees:</strong> per online payment, at your Razorpay or
              Cashfree rates. Only if you sell through WhatsApp.
            </li>
            <li>
              <strong className="font-semibold">Meta’s verified badge:</strong> optional, paid to Meta.
            </li>
          </ul>
          <p>
            <a href={site.links.pricingCalculator} className="font-semibold text-accent-2 underline underline-offset-[3px]">
              Estimate your monthly WhatsApp cost
            </a>
          </p>
        </Section>

        <Section id="faq" title="Questions about getting started">
          <dl className="space-y-6">
            {setupChecklistFaq.map((item) => (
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
                Ready to connect your number?
              </h2>
              <p className="text-[16px] leading-relaxed text-muted">
                {site.name} uses the official WhatsApp Business Platform. Create an account, connect your number from the
                dashboard, and start your paid trial of the {trialPlanName} plan when you’re ready to send.
              </p>
              <div className="flex flex-wrap gap-3">
                <Button href={site.links.signup} size="lg">
                  {TRIAL_CTA}
                </Button>
                <Button href={`${site.links.contact}#support`} variant="secondary" size="lg">
                  Ask for help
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

export default SetupChecklistPage
