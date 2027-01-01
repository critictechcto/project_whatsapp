import { useState } from 'react'
import { Check } from 'lucide-react'
import { Container } from '../../../components/ui/Container'
import { Reveal } from '../../../components/ui/Reveal'
import { ScrollDepth } from '../../../components/ui/ScrollDepth'
import { SectionHeader } from '../../../components/ui/SectionHeader'
import { sampleAccepted, sampleCurl } from '../../../config/developerApi'
import { helpHref } from '../../../config/site'
import { cn } from '../../../lib/cn'

/** The developer guide (help centre), which has the full reference and Node, PHP and Python examples. */
const DEVELOPER_GUIDE_SLUG = 'developer-api'

// Exactly what v1 of the developer API does (docs/contracts/developer-api.md): one approved template
// to one person per request. No webhooks to the business's system, no free-form messages, no test keys.
const snippets = {
  request: { label: 'Send a template', code: sampleCurl() },
  response: { label: 'Response (202)', code: JSON.stringify(sampleAccepted, null, 2) },
}

const points = [
  'One request sends one approved template to one person, such as a welcome message at sign-up',
  'Utility templates on every plan; marketing templates need a plan with campaigns',
  'A reference on every message, so a retry never sends it twice',
  'People who opted out get nothing, and each permission is recorded',
  'Keys shown once, a daily limit, and an activity list with the IP address of every request',
]

export function Developers() {
  const [active, setActive] = useState<keyof typeof snippets>('request')

  return (
    <section id="developers" className="bg-ink py-16 text-paper md:py-28">
      <Container className="grid gap-12 lg:grid-cols-12 lg:gap-10">
        <div className="lg:col-span-5">
          <SectionHeader
            inverse
            index="11"
            eyebrow="Developers"
            title="Send WhatsApp messages from your own code."
            description="Your website or app sends one request and UpChatz sends an approved WhatsApp template through the official WhatsApp Business Platform: it checks your plan, the number and the person’s permission, saves the contact and queues the message."
          />
          <p className="mt-6 inline-flex items-center gap-2 rounded-full border border-paper/25 px-3 py-1 font-mono text-[12px] uppercase tracking-wide text-paper/85">
            <span className="size-1.5 rounded-full bg-[#8fd0ab]" aria-hidden="true" />
            On every plan
          </p>
          <ul className="mt-8 space-y-3 text-[15px] text-paper/85">
            {points.map((point) => (
              <li key={point} className="flex gap-2.5">
                <Check className="mt-0.5 size-4 shrink-0 text-[#8fd0ab]" aria-hidden="true" />
                {point}
              </li>
            ))}
          </ul>
          <p className="mt-8 text-[14px] text-paper/70">
            Call it from your server only, never from a browser or a phone app.{' '}
            <a
              href={helpHref(DEVELOPER_GUIDE_SLUG)}
              className="text-paper underline decoration-paper/40 underline-offset-[3px] hover:decoration-paper max-md:inline-flex max-md:min-h-11 max-md:items-center"
            >
              Read the developer guide
            </a>
          </p>
        </div>

        <Reveal delay={120} className="min-w-0 lg:col-span-7 lg:pt-10">
          <ScrollDepth>
            <div className="overflow-hidden rounded-xl border border-paper/15 bg-[#0a1d17]">
              <p className="border-b border-paper/10 px-4 py-2 font-mono text-[11.5px] text-paper/60 md:pointer-coarse:text-[12px]">
                Accepted means queued, not delivered: the API page shows what happened next.
              </p>
              <div className="flex items-center gap-1 border-b border-paper/10 px-3 py-2">
                {(Object.keys(snippets) as Array<keyof typeof snippets>).map((key) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={active === key}
                    onClick={() => setActive(key)}
                    className={cn(
                      'rounded-md px-3 py-1.5 font-mono text-[12px] transition-colors touch:min-h-11',
                      active === key ? 'bg-paper/10 text-paper' : 'text-paper/60 hover:text-paper',
                    )}
                  >
                    {snippets[key].label}
                  </button>
                ))}
              </div>
              <pre
                key={active}
                className="fade-up overflow-x-auto p-5 font-mono text-[12.5px] leading-[1.7] text-paper/85"
              >
                <code>{snippets[active].code}</code>
              </pre>
            </div>
          </ScrollDepth>
        </Reveal>
      </Container>
    </section>
  )
}
