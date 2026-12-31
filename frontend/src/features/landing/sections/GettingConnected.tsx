import { Check } from 'lucide-react'
import { Container } from '../../../components/ui/Container'
import { Reveal } from '../../../components/ui/Reveal'
import { SectionHeader } from '../../../components/ui/SectionHeader'
import { TiltCard } from '../../../components/ui/TiltCard'
import { helpHref, site } from '../../../config/site'
import { SwipeRow } from './SwipeRow'

const cards = [
  {
    title: 'Your phone number',
    points: [
      'Any number your business owns — mobile, landline or toll-free',
      'It must be able to receive a one-time code by SMS or voice call',
      'It can’t be active on WhatsApp or the WhatsApp Business app',
      'One number connects to one WhatsApp Business Account at a time',
    ],
  },
  {
    title: 'Already using WhatsApp on it?',
    points: [
      'Simplest: use another number for customer messaging, and keep the app on your current one',
      'Or free the number: back up your chats, delete the WhatsApp account on it and wait a few minutes',
      'Deleting the account removes its chat history, and the app stops working on that number',
    ],
  },
  {
    title: 'Display name',
    points: [
      'This is the business name customers see in WhatsApp',
      'It must match or clearly relate to your business or brand',
      'Meta reviews it against their display name guidelines',
      'You can request a change later if your brand changes',
    ],
  },
  {
    title: 'Coming from another provider',
    points: [
      'Your number can be moved to us without changing it',
      'Your Meta business verification stays with your business',
      'Your old provider must release or disconnect the number first',
      'Write to us before you start, so we can check the steps with you',
    ],
  },
]

const limits: Array<[string, string, string]> = [
  ['Start sending messages', 'Yes', 'Yes'],
  ['Replying to customers who message you', 'Not limited by tier', 'Not limited by tier'],
  [
    'Business-initiated messages',
    'Starts at 250 different customers outside an open chat in a moving 24 hours; 2,000 good-quality messages in 30 days can also raise it to 2,000',
    'One way to reach 2,000; then 10K, 100K and unlimited as Meta raises it with good quality. Shared across your business portfolio',
  ],
  ['Phone numbers', 'A small number', 'More numbers per business'],
  ['Verified business badge', 'Not eligible', 'Eligible to apply'],
  ['What Meta asks for', 'Nothing extra', 'Business documents such as GST certificate, Udyam or incorporation certificate'],
]

/** Key help guides, by slug and plain title: the landing bundle never loads the help centre's registry. */
const keyGuides: Array<[slug: string, title: string]> = [
  ['how-setup-works', 'How setup works'],
  ['connect-whatsapp-number', 'Connect your number'],
  ['meta-payment-method', 'Add a payment method at Meta'],
  ['setup-problems', 'Fix setup problems'],
]

const guideLink =
  'font-medium text-accent-2 underline decoration-accent-2/40 underline-offset-[3px] hover:decoration-accent-2 touch:inline-flex touch:min-h-11 touch:items-center'

/** One quiet line of step-by-step guides from the help centre. */
function SetupGuides() {
  return (
    <nav
      aria-labelledby="setup-guides-title"
      className="mt-8 flex flex-wrap items-baseline gap-x-5 gap-y-1 border-t border-line pt-5 text-[15px] md:mt-10"
    >
      <h3 id="setup-guides-title" className="w-full font-semibold text-ink sm:w-auto">
        Step-by-step guides
      </h3>
      <ul className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
        {keyGuides.map(([slug, title]) => (
          <li key={slug}>
            <a href={helpHref(slug)} className={guideLink}>
              {title}
            </a>
          </li>
        ))}
        <li>
          <a href={site.links.help} className={guideLink}>
            See all guides
          </a>
        </li>
      </ul>
    </nav>
  )
}

export function GettingConnected() {
  return (
    <section id="requirements" className="border-t border-line py-16 md:py-28">
      <Container>
        <SectionHeader
          index="06"
          eyebrow="Getting connected"
          title="What you need before you connect."
          description="Most businesses finish setup in one sitting. These are Meta’s requirements, laid out plainly so there are no surprises halfway through."
        />

        <SwipeRow
          as="div"
          label="What you need"
          itemName="requirement"
          wrapperClassName="mt-10 md:mt-14"
          className="grid gap-5 md:grid-cols-2"
        >
          {cards.map((card, i) => (
            <Reveal as="article" key={card.title} delay={(i % 2) * 100} className="flex">
              <TiltCard max={3} className="w-full rounded-xl border border-line bg-card p-5 md:p-7">
                <h3 className="text-[18px] font-semibold tracking-[-0.01em]">{card.title}</h3>
                <ul className="mt-4 space-y-2 text-[14.5px] leading-relaxed text-muted md:space-y-2.5 md:text-[15px]">
                  {card.points.map((point) => (
                    <li key={point} className="flex gap-2.5">
                      <Check className="mt-1 size-4 shrink-0 text-accent-2" aria-hidden="true" />
                      <span>{point}</span>
                    </li>
                  ))}
                </ul>
              </TiltCard>
            </Reveal>
          ))}
        </SwipeRow>

        <SetupGuides />

        <Reveal className="mt-12 grid grid-cols-1 gap-6 md:mt-16 md:gap-10 lg:grid-cols-12">
          <div className="lg:col-span-4">
            <h3 className="font-display text-[1.6rem] font-semibold leading-[1.1] tracking-[-0.025em]">
              Do you need Meta business verification?
            </h3>
            <p className="mt-4 text-[15.5px] leading-relaxed text-muted">
              Not to get started. You can connect and send right away. Verification unlocks higher sending limits and
              is worth doing once you plan to message your full customer list — {site.name} helps you prepare the
              documents.
            </p>
            <p className="mt-4 text-[15.5px]">
              <a
                href={site.links.setupChecklist}
                className="inline-flex min-h-11 items-center font-semibold text-accent-2 underline underline-offset-[3px]"
              >
                See the full setup checklist
              </a>
            </p>
          </div>
          <div className="min-w-0 lg:col-span-8">
            {/* Phones: column labels once at the top; each value keeps its label for screen readers. */}
            <div className="md:hidden">
              <p
                aria-hidden="true"
                className="grid grid-cols-2 gap-4 border-b border-ink pb-2 font-mono text-[12px] uppercase tracking-[0.1em]"
              >
                <span className="text-muted">Unverified</span>
                <span className="text-accent-2">Verified</span>
              </p>
              <dl className="divide-y divide-line border-b border-line">
                {limits.map(([capability, unverified, verified]) => (
                  <div key={capability} className="py-3">
                    <dt className="text-[15px] font-semibold">{capability}</dt>
                    <dd className="mt-1 grid grid-cols-2 gap-4 text-[14px] leading-snug">
                      <span className="text-muted">
                        <span className="sr-only">Unverified: </span>
                        {unverified}
                      </span>
                      <span>
                        <span className="sr-only">Verified: </span>
                        {verified}
                      </span>
                    </dd>
                  </div>
                ))}
              </dl>
            </div>

            <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[560px] border-collapse text-left text-[14.5px]">
              <caption className="sr-only">Unverified versus verified business on WhatsApp</caption>
              <thead>
                <tr className="border-b border-ink">
                  <th scope="col" className="w-[34%] py-3 pr-4 font-mono text-[11px] font-normal touch:text-[12px] uppercase tracking-[0.12em] text-muted">
                    Capability
                  </th>
                  <th scope="col" className="py-3 pr-4 font-semibold">
                    Without verification
                  </th>
                  <th scope="col" className="py-3 font-semibold">
                    With verification
                  </th>
                </tr>
              </thead>
              <tbody>
                {limits.map(([capability, unverified, verified]) => (
                  <tr key={capability} className="border-b border-line align-top">
                    <th scope="row" className="py-3.5 pr-4 font-medium">
                      {capability}
                    </th>
                    <td className="py-3.5 pr-4 text-muted">{unverified}</td>
                    <td className="py-3.5">{verified}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
            <p className="mt-4 text-[13px] text-muted">
              Messaging limits are set by Meta and change from time to time. Your dashboard shows your current limit
              when Meta reports it, with an estimate of how much is left.
            </p>
          </div>
        </Reveal>
      </Container>
    </section>
  )
}
