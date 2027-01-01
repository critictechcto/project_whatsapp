import { Accordion, type AccordionItem } from '../../../components/ui/Accordion'
import { Container } from '../../../components/ui/Container'
import { Reveal } from '../../../components/ui/Reveal'
import { SectionHeader } from '../../../components/ui/SectionHeader'
import { metaFees, numberRule, site } from '../../../config/site'
import { trialPlanName } from '../lib/trialCopy'

const faqs: AccordionItem[] = [
  {
    question: 'Do I need a new phone number?',
    answer:
      `Not necessarily. Any number your business owns that can receive an SMS or voice call works, including landlines. ${numberRule.rule} ${numberRule.ifActive}`,
  },
  {
    question: 'Can I keep using the WhatsApp Business app on my phone?',
    answer:
      `Not on the same number: a number connected to ${site.name} can’t stay on the WhatsApp Business app today. Keep the app on your current number and use another number for ${site.name}, or free your current number: back up your chats, delete the WhatsApp account on it and wait a few minutes. ${numberRule.historyLost}`,
  },
  {
    question: 'Does my business need to be verified by Meta?',
    answer:
      'Not to start. Under Meta’s current rules every new business can message up to 250 different customers outside an open chat in a moving 24 hours, and reply to anyone who messages them. Verifying your business, with documents like a GST certificate, is one way to reach 2,000; sending 2,000 good-quality messages in 30 days is another. Verification can also allow more numbers.',
  },
  {
    question: 'What will I pay in total?',
    answer: `Your ${site.name} plan, plus Meta’s own message charges, which depend on the category (marketing, utility, authentication or service). ${metaFees.promise} ${metaFees.howYouPay} ${metaFees.serviceWindow} ${site.gstRate > 0 ? `Plan prices exclude ${site.gstRate}% GST.` : 'No GST is added to plan prices.'}`,
  },
  {
    question: 'Will my number get banned?',
    answer:
      'Using the official API is fully allowed, so the risk that comes with QR-code tools doesn’t apply. What can still hurt a number is messaging people who didn’t opt in, which leads to blocks and reports. We require opt-in records, process STOP requests automatically and show your quality rating so you can act early.',
  },
  {
    question: 'How long does template approval take?',
    answer:
      'Meta reviews templates automatically. Most are approved within minutes; some take up to 24 hours. If one is rejected, we show Meta’s reason so you can edit and resubmit.',
  },
  {
    question: 'Can I message my whole customer list at once?',
    answer:
      'Yes, everyone on it who has opted in. Meta limits how many different customers you can message outside an open chat in 24 hours, so the dashboard shows an estimate of what’s left and warns you when a campaign is bigger. Large campaigns are queued, you see a cost estimate before sending, and a campaign pauses if Meta restricts your number.',
  },
  {
    question: 'Can several team members reply from one number?',
    answer:
      'Yes. Every plan includes a shared inbox with conversation assignment, internal notes and roles, so your whole team can work from the same WhatsApp number.',
  },
  {
    question: 'Do you have an API?',
    answer:
      'Yes, on every plan. Your own server can send an approved WhatsApp template to one person with one request, such as a welcome message when someone signs up. Utility templates work on every plan; marketing templates need a plan with campaigns. Delivery updates show on the API page in the dashboard: there are no webhooks to your own system yet.',
  },
  {
    question: 'How does the trial work?',
    answer:
      `The trial is a single payment for the ${trialPlanName} plan, and nothing is charged automatically when it ends. If you then subscribe monthly to any plan within the offer window, your first month is discounted, and after that the plan’s normal price is charged by auto-pay. If you don’t choose a plan, replies and other messages to your customers stop when the trial ends; your chats and contacts stay. The pricing section shows the current trial price, length and discount.`,
  },
  {
    question: 'Can I cancel anytime?',
    answer:
      'Yes. Cancel in your dashboard at any time: auto-pay stops, you aren’t charged again, and you keep access until the end of the month or year you’ve paid for. After that, replies to customers stop until you choose a plan again; your chats and contacts stay. Because your WhatsApp Business Account belongs to you, you keep your number, templates and verification if you leave.',
  },
]

export function Faq() {
  return (
    <section id="faq" className="border-t border-line py-16 md:py-28">
      <Container className="grid gap-12 max-md:gap-8 lg:grid-cols-12 lg:gap-10">
        <div className="lg:col-span-4">
          <SectionHeader index="12" eyebrow="FAQ" title="Questions we hear every week." />
          <p className="mt-6 text-[15.5px] leading-relaxed text-muted">
            Something not covered here? Email{' '}
            <a href={`mailto:${site.email.sales}`} className="text-ink underline decoration-line underline-offset-4 hover:decoration-ink max-md:py-3">
              {site.email.sales}
            </a>{' '}
            and a real person will reply within one working day.
          </p>
        </div>
        <Reveal delay={120} className="lg:col-span-8">
          <Accordion items={faqs} />
        </Reveal>
      </Container>
    </section>
  )
}
