/*
 * LEGAL REVIEW REQUIRED: these terms are a plain-language draft written from how the product works.
 * Have a lawyer review them (limitation of liability, indemnity, governing law and jurisdiction,
 * consumer and IT law, Meta and payment gateway terms). `site.legal` in config/site.ts holds the operator details.
 */
import { legalReady, sectionHref, site } from '../../config/site'
import { LegalDetails } from './LegalDetails'
import { trialPlanName } from '../landing/lib/trialCopy'
import { PageLayout } from './PageLayout'
import { BulletList, ProseSection, TextLink } from './prose'

const META_POLICY_URL = 'https://business.whatsapp.com/policy'

export function TermsPage() {
  const { name, legal } = site
  const supportMail = `mailto:${site.email.support}`
  const courts = legal.jurisdictionCity.trim() ? `the courts at ${legal.jurisdictionCity}, India` : 'the courts of India'

  return (
    <PageLayout
      title={`Terms of service — ${name}`}
      description={`The terms that apply when a business uses ${name} to message customers and sell on the WhatsApp Business Platform.`}
      eyebrow="Legal"
      heading="Terms of service"
      lead={`These terms are an agreement between ${name} and the business that creates a ${name} account. By creating an account or using the service, you accept them on behalf of that business.`}
      aside={<LegalDetails />}
      noindex={!legalReady}
      canonicalPath="terms/"
    >
      <ProseSection id="service" title="The service">
        <p>
          {name} is software that lets a business connect its own WhatsApp number to Meta’s official WhatsApp Business
          Platform (Cloud API), and use it to send campaigns and reminders, reply from a shared inbox, run automations,
          and take orders on WhatsApp. {name} is an independent product and is not affiliated with or endorsed by Meta.
          Your use of WhatsApp is also governed by Meta’s terms and policies.
        </p>
      </ProseSection>

      <ProseSection id="accounts" title="Accounts and workspaces">
        <BulletList>
          <li>You must give accurate details and be authorised to act for the business that owns the workspace.</li>
          <li>
            Keep sign-in details secure. You are responsible for what happens in your workspace, including the actions
            of team members you invite and the roles you give them.
          </li>
          <li>Tell us promptly at {site.email.support} if you think your account has been misused.</li>
        </BulletList>
      </ProseSection>

      <ProseSection id="acceptable-use" title="Acceptable use and WhatsApp rules">
        <p>
          You must follow applicable law and Meta’s{' '}
          <TextLink href={META_POLICY_URL} external>
            WhatsApp Business Messaging Policy and Commerce Policy
          </TextLink>
          . In particular, you agree to:
        </p>
        <BulletList>
          <li>message only people who have given you recorded opt-in to receive WhatsApp messages from you;</li>
          <li>
            use message templates approved by Meta for business-initiated messages outside the 24-hour customer service
            window;
          </li>
          <li>honour STOP and other opt-out requests promptly;</li>
          <li>not send spam, misleading content, or messages about goods and services that Meta’s policies prohibit;</li>
          <li>not use {name} to break the law, infringe others’ rights, or harm the service or other users.</li>
        </BulletList>
        <p>
          Meta sets messaging limits and quality ratings, reviews templates, and may restrict or ban a number or
          business account. {name} does not control those decisions. We may suspend features or accounts that put the
          service, other customers or WhatsApp access at risk.
        </p>
      </ProseSection>

      <ProseSection id="commerce" title="Selling on WhatsApp">
        <BulletList>
          <li>
            You are the seller. You are responsible for your products and their descriptions, prices, stock, delivery,
            returns, refunds, customer service, invoices and taxes.
          </li>
          <li>
            {name} provides software only. We are not a party to transactions between you and your buyers and are not
            responsible for their performance.
          </li>
          <li>
            Buyers pay through your own Razorpay or Cashfree account. {name} does not receive or hold buyers’ money;
            your payment gateway’s terms apply to those payments.
          </li>
          <li>You must handle buyers’ personal data lawfully, including giving them any notices the law requires.</li>
        </BulletList>
      </ProseSection>

      <ProseSection id="plans" title="Trial, plans and payment">
        <p>
          <strong className="font-semibold">Paid trial.</strong> New workspaces start with a paid trial of our{' '}
          {trialPlanName} plan. The trial’s price and length are shown on the{' '}
          <TextLink href={sectionHref('pricing')}>pricing page</TextLink> and in the dashboard before you pay. The trial
          is a single payment: it does not renew, and nothing is charged automatically when it ends. The trial starts
          when your payment is confirmed. Until the trial or a plan is paid, you can sign in, look around and connect one
          WhatsApp number, but you can’t send messages and your store is off. A business can buy the trial once; we may
          refuse a trial purchase when the workspace, its owner’s account or email address, or one of its WhatsApp
          numbers has already had one. If the trial is paid twice for the same workspace (for example, from two
          browser tabs), the extra payment is refunded in full.
        </p>
        <p>
          <strong className="font-semibold">First-month offer.</strong> If you bought the trial, your first month on
          any plan is discounted when you subscribe monthly during the trial or within the number of days after it
          shown in the dashboard. The discount, the amount you pay and the date of the next charge are shown before
          you pay. The offer can be used once, for one monthly period. If you subscribe during the trial, your plan
          applies straight away and your discounted month is counted from the day the trial ends. Annual plans are
          charged at their normal price, without the offer.
        </p>
        <p>
          <strong className="font-semibold">Plans and auto-pay.</strong> Prices are in Indian rupees.{' '}
          {site.gstRate > 0
            ? `GST is added at ${site.gstRate}% or the rate that applies at the time.`
            : "We don't charge GST while we aren't GST-registered; if that changes, GST will be added at the rate that applies and shown at checkout before you pay."}{' '}
          Plans are paid in advance, monthly or annually, by auto-pay, at the price shown at checkout. When you approve
          auto-pay, Razorpay charges the payment method you authorise: the first period at once (the discounted first
          month, if the offer applies), and then the plan’s normal price at the start of each billing period until you
          cancel. Your bank may ask you to approve some charges, and not every payment method is available for every
          amount. If you paid for a plan period without auto-pay before it became the only option, that period runs to
          its end; to continue, you subscribe by auto-pay. Plan limits (such as numbers, team members and contacts) are
          shown on the pricing page and in the dashboard. We may change prices or plans with notice before your next
          billing period.
        </p>
        <p>
          <strong className="font-semibold">Cancelling.</strong> You can cancel in the dashboard at any time. Auto-pay
          stops, you are not charged again, and your plan stays active until the end of the period you have already
          paid for, including a discounted first month. If you choose to cancel immediately, your plan ends at once.
        </p>
        <p>
          <strong className="font-semibold">When your trial or plan ends.</strong> When your trial or plan ends and no
          new plan is paid (including when you cancel immediately, or when a payment can’t be collected after the
          payment gateway’s retries), you can no longer send WhatsApp messages from {name}: inbox replies, templates,
          automated replies, chatbot flows and campaigns stop, and messages that were still waiting to be sent are not
          sent, even if you subscribe again later. Updates about orders and bookings that your customers placed before
          then, such as status changes, payment links and reminders, are still sent. You can still sign in, receive and
          read messages, see your contacts and history, and manage billing. Sending starts again once a new plan is
          paid.
        </p>
        <p>
          <strong className="font-semibold">WhatsApp charges from Meta.</strong> Under Meta’s current pricing, Meta
          charges for certain WhatsApp messages and bills those charges to your own WhatsApp Business Account, not
          through {name}. Meta sets and may change those prices.
        </p>
      </ProseSection>

      <ProseSection id="data" title="Your data">
        <p>
          You own the content and data you bring to {name}. You give us permission to process it only to provide and
          improve the service, as described in our privacy policy. For your contacts’ and buyers’ personal data, you
          are the data fiduciary and we process it on your behalf.
        </p>
      </ProseSection>

      <ProseSection id="availability" title="Availability and changes to the service">
        <p>
          We work to keep {name} available and reliable, but we do not promise it will be uninterrupted or error-free.
          The service depends on third parties, including Meta’s WhatsApp Business Platform, payment gateways and
          hosting providers, whose outages or changes can affect it. We may add, change or remove features over time.
        </p>
      </ProseSection>

      <ProseSection id="liability" title="Disclaimers and limitation of liability">
        <p>
          To the extent the law allows, the service is provided “as is”, and {name} is not liable for indirect or
          consequential losses, lost profits or revenue, lost data, or losses caused by Meta, payment gateways or other
          third parties, including restrictions on your WhatsApp number. To the extent the law allows, our total
          liability for any claim relating to the service is limited to the fees you paid us for the service in the
          three months before the claim arose.
        </p>
        <p>
          You agree to compensate {name} for claims and losses that arise from your messages, your products and
          sales, or your breach of these terms or the law.
        </p>
      </ProseSection>

      <ProseSection id="termination" title="Cancellation, suspension and termination">
        <p>
          You can cancel your subscription at any time; it stays active until the end of the paid period. We may suspend
          or end your access if you seriously or repeatedly break these terms, fail to pay, or if the law or Meta
          requires it. Where reasonable, we will give notice first. After termination you can ask for an export of your
          data for a limited period, after which we delete it as set out in our privacy policy.
        </p>
      </ProseSection>

      <ProseSection id="law" title="Governing law">
        <p>
          These terms are governed by the laws of India. Subject to applicable law, disputes are subject to the
          exclusive jurisdiction of {courts}.
        </p>
      </ProseSection>

      <ProseSection id="changes" title="Changes to these terms">
        <p>
          We may update these terms. We will change the effective date above and, for material changes, notify account
          owners by email or in the dashboard before they take effect. Continuing to use {name} after that means you
          accept the updated terms.
        </p>
      </ProseSection>

      <ProseSection id="contact" title="Contact">
        <p>
          Questions about these terms: <TextLink href={supportMail}>{site.email.support}</TextLink>.
        </p>
      </ProseSection>
    </PageLayout>
  )
}
