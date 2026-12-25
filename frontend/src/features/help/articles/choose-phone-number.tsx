// Guide: which number to connect. Sources: Meta research topic 4 [O] (ownership, SMS or call, no short
// codes, landline/toll-free/VoIP by phone call, IVR advice, two-step PIN, number cap); the coordinator's
// wording basis (numberRule in config/site.ts): UpChatz doesn't offer keeping the app on the number.
// Plan number limits come from config/site.ts plans.
import { numberRule, plans, site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function ChoosePhoneNumber() {
  const numbers = plans.map((plan) => `${plan.name}: ${plan.limits.find((limit) => /number/i.test(limit)) ?? ''}`.trim())

  return (
    <>
      <GuideSection id="what-works">
        <List>
          <li>A number your business owns: mobile, landline or toll-free. Short codes don’t work.</li>
          <li>It must receive an SMS or a phone call, because Meta sends a code to it.</li>
          <li>
            {numberRule.rule} {numberRule.ifActive}
          </li>
        </List>
        <p>A mobile number is usually the easiest. A new SIM used only for {site.name} works well.</p>
        <Callout tone="important" title="The WhatsApp app stops working on a connected number">
          <p>
            Once a number is connected to {site.name}, you use it from {site.name}, not from the WhatsApp or WhatsApp
            Business app. Keep the app on another number if you still need it.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="check-number">
        <Steps label="Check your number">
          <Step title="Make sure you can receive the code" see="an SMS or a call reaching that number.">
            <p>Keep the phone with you, switched on, with signal. A landline needs someone to answer the call.</p>
          </Step>
          <Step title="Check that it isn’t on WhatsApp" see="no WhatsApp or WhatsApp Business account on that number.">
            <p>
              If the number is on WhatsApp, the WhatsApp Business app or another provider, see{' '}
              <GuideLink slug="number-already-on-whatsapp" />.
            </p>
          </Step>
          <Step title="Check for an old two-step PIN" see="no PIN, or one you know.">
            <p>
              If the number was used with the WhatsApp Business Platform before, it may have a six-digit two-step
              verification PIN. If connecting stops because of it, see{' '}
              <GuideLink slug="setup-problems" hash="number-and-code" />.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="landline">
        <p>Landline, toll-free and internet (VoIP) numbers can work. In Meta’s window:</p>
        <List>
          <li>
            choose to get the code by <Ui>phone call</Ui>, not SMS;
          </li>
          <li>allow international calls on the line, because the call may come from abroad;</li>
          <li>turn off call forwarding and any menu that answers the call (“press 1 for…”).</li>
        </List>
        <p>Numbers that always answer with a menu may not work at all, so avoid them.</p>
      </GuideSection>

      <GuideSection id="how-many">
        <p>Your {site.name} plan sets how many numbers you can connect:</p>
        <List>
          {numbers.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </List>
        <p>
          Meta also has its own limit: under its current rules, a new business portfolio can have two numbers, and more
          after business verification.
        </p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Number ready? Go on to <GuideLink slug="connect-whatsapp-number" />. Is it still on WhatsApp? See{' '}
          <GuideLink slug="number-already-on-whatsapp" />.
        </p>
      </GuideSection>
    </>
  )
}
