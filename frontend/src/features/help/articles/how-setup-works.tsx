// Guide: the whole setup path. Sources: the other guides (each step links to its own), metaFees and
// trialCopy for money (never typed-in prices), Meta research topics 4, 6, 7 and 8 for Meta's parts.
import { metaFees, numberRule, sectionHref, site } from '../../../config/site'
import { usePublicPrices } from '../../landing/lib/pricing'
import { trialOfPlan } from '../../landing/lib/trialCopy'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function HowSetupWorks() {
  const pricing = usePublicPrices()
  const prices = pricing.status === 'ready' ? pricing.prices : null
  const trialOffer = trialOfPlan(prices?.trial ?? null, prices?.gstRatePercent ?? 0)

  return (
    <>
      <GuideSection id="what-you-need">
        <p>Keep these ready before you begin:</p>
        <List>
          <li>An email address you can open, for your {site.name} account.</li>
          <li>Your own Facebook account. You log in to Meta with it.</li>
          <li>Your business name, address and website (if you have one), written as on your business documents.</li>
          <li>
            A phone number that can receive an SMS or a call. {numberRule.rule}
          </li>
          <li>A way to pay Meta for messages: UPI or a card.</li>
          <li>A way to pay for {site.name}: the trial is paid online through Razorpay.</li>
        </List>
        <p>
          Not sure what a word means? See <GuideLink slug="words-explained" />.
        </p>
      </GuideSection>

      <GuideSection id="steps-in-order">
        <p>Each step has its own guide. Do them in this order.</p>
        <Steps label="The setup steps">
          <Step
            title={<GuideLink slug="create-upchatz-account">Create your {site.name} account</GuideLink>}
            see={<>your dashboard’s <Ui>Home</Ui> page with your setup steps.</>}
          >
            <p>Sign up, name your workspace and confirm your email.</p>
          </Step>
          <Step
            title={<GuideLink slug="facebook-account">Prepare your Facebook account</GuideLink>}
            see="two-factor authentication turned on for your Facebook account."
          >
            <p>Use your own account and protect it with a second check at login. Meta may ask for it.</p>
          </Step>
          <Step
            title={<GuideLink slug="meta-business-portfolio">Create a Meta business portfolio</GuideLink>}
            see="your business’s name in Meta Business Suite, with your business details filled in."
          >
            <p>
              The portfolio holds your WhatsApp account at Meta. You can also create it during the next steps. Then{' '}
              <GuideLink slug="meta-business-details">add your business details</GuideLink>.
            </p>
          </Step>
          <Step
            title={<GuideLink slug="choose-phone-number">Choose the phone number</GuideLink>}
            see="a number you own that can receive a code, and that is not on WhatsApp."
          >
            <p>
              {numberRule.ifActive} See <GuideLink slug="number-already-on-whatsapp" />.
            </p>
          </Step>
          <Step
            title={<GuideLink slug="connect-whatsapp-number">Connect the number to {site.name}</GuideLink>}
            see={<>the message <Ui>WhatsApp is connected</Ui> in {site.name}.</>}
          >
            <p>
              Press <Ui>Connect WhatsApp</Ui> in the dashboard and finish Meta’s window. Meta reviews your{' '}
              <GuideLink slug="whatsapp-display-name">display name</GuideLink>.
            </p>
          </Step>
          <Step
            title={<GuideLink slug="meta-payment-method">Add a payment method at Meta</GuideLink>}
            see="your UPI balance or card in Meta’s billing settings."
          >
            <p>{metaFees.billedByMeta}</p>
          </Step>
          <Step
            title={<GuideLink slug="upchatz-trial-and-plans">Start your {site.name} trial</GuideLink>}
            see={<>the message <Ui>Your trial has started</Ui>.</>}
          >
            <p>Nothing can be sent from {site.name} until the trial or a plan is paid.</p>
          </Step>
          <Step
            title={<GuideLink slug="first-message">Send and receive your first message</GuideLink>}
            see={<>your test message in the {site.name} <Ui>Inbox</Ui>, and your reply on your phone.</>}
          />
        </Steps>
      </GuideSection>

      <GuideSection id="what-costs-money">
        <List>
          <li>
            <strong className="font-semibold text-ink">Your {site.name} plan.</strong> You start with {trialOffer}: one
            payment, with no automatic charge after it. See <GuideLink slug="upchatz-trial-and-plans" /> and{' '}
            <TextLink href={sectionHref('pricing')}>plans and prices</TextLink>.
          </li>
          <li>
            <strong className="font-semibold text-ink">Meta’s message charges.</strong> {metaFees.howYouPay}{' '}
            {metaFees.serviceWindow} {metaFees.ratesChange}{' '}
            <TextLink href={site.links.pricingCalculator}>Estimate your monthly cost</TextLink>.
          </li>
          <li>
            <strong className="font-semibold text-ink">Meta’s verified badge.</strong> Optional, and paid to Meta.
          </li>
        </List>
        <p>{metaFees.promise}</p>
      </GuideSection>

      <GuideSection id="how-long">
        <p>
          You can often finish the steps in one sitting. Some parts wait for Meta: it reviews display names, and Meta says
          a business verification review takes from about 10 minutes to 14 working days. You don’t need business
          verification to start sending.
        </p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Start with <GuideLink slug="create-upchatz-account" />.
        </p>
      </GuideSection>
    </>
  )
}
