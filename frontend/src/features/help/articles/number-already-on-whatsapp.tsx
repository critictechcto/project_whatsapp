// Guide: a number already on WhatsApp or with another provider. Sources: the coordinator's wording
// basis (numberRule: suggest another number first; keeping the app on the number is not offered);
// Meta research topic 4 [O] (back up, Settings > Account > Delete my account, wait up to 3 minutes,
// history lost; another provider) and topic 9 errors [O] (2494064, 2655093/3441079/3441095, 3441073,
// 3441150/2655123). Backing up chats is described generally: the research gives no exact path.
import { numberRule, site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function NumberAlreadyOnWhatsapp() {
  return (
    <>
      <GuideSection id="choose">
        <p>
          {numberRule.rule} Meta refuses a number that is still active there. You have two choices:
        </p>
        <List ordered>
          <li>
            <strong className="font-semibold text-ink">Use another number</strong> for {site.name}, and keep the app on
            your current number. This is the easiest choice.
          </li>
          <li>
            <strong className="font-semibold text-ink">Free your current number</strong>: back up your chats, delete the
            WhatsApp account on it and wait a few minutes.
          </li>
        </List>
        <Callout tone="warning" title="Deleting the account can’t be undone">
          <p>
            {numberRule.historyLost} {site.name} doesn’t offer keeping the WhatsApp Business app on a connected number.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="use-another-number">
        <p>
          Any number your business owns that can receive an SMS or a call works. See{' '}
          <GuideLink slug="choose-phone-number" />, then <GuideLink slug="connect-whatsapp-number" />. You can tell your
          customers about the new number from the app on your old one.
        </p>
      </GuideSection>

      <GuideSection id="delete-whatsapp-account">
        <p>This works the same for WhatsApp and for the WhatsApp Business app.</p>
        <Steps label="Free the number">
          <Step title="Back up your chats" see="a recent backup in the app’s chat backup settings.">
            <p>In the app’s settings (usually Settings, Chats, Chat backup), back up your chats, so you keep a copy.</p>
          </Step>
          <Step
            title="Delete the WhatsApp account on that number"
            see="the app asking you to register a number, as if newly installed."
          >
            <p>
              In the app, open <Ui>Settings</Ui>, then <Ui>Account</Ui>, then <Ui>Delete my account</Ui> (the same menu in
              most versions), and confirm with the phone number.
            </p>
          </Step>
          <Step title="Wait a few minutes" see={`Meta accepting the number when you connect it to ${site.name}.`}>
            <p>Then connect the number to {site.name}. Don’t register it on the app again.</p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="another-provider">
        <p>
          If another company already connects this number to the WhatsApp Business Platform, the number usually has to be
          disconnected there first. Ask that provider how to disconnect or release it, or use another number.
        </p>
        <p>
          Not sure? <TextLink href={`mailto:${site.email.support}`}>Write to us</TextLink> before you start, with the number
          and the provider’s name.
        </p>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="Meta says the number is already registered on WhatsApp">
          <p>
            The account was deleted only a moment ago, or not at all. Wait a few minutes after deleting it and try again.
            Check that no phone has registered the number on the app again.
          </p>
        </Problem>
        <Problem title="Setup didn’t finish because of a two-step verification PIN">
          <p>
            A number that already has a different two-step verification PIN can fail to connect (Meta error 133005).{' '}
            {site.name} then asks for the PIN: enter it and press <Ui>Register with this PIN</Ui>. If you don’t know it, turn
            the PIN off, then press <Ui>Retry without a PIN</Ui>. Where to turn it off:
          </p>
          <List>
            <li>
              If the number is still on the WhatsApp or WhatsApp Business app, the setting is usually in the app under{' '}
              <Ui>Settings</Ui>, <Ui>Account</Ui>, <Ui>Two-step verification</Ui>.
            </li>
            <li>
              If it was used with the WhatsApp Business Platform before, open WhatsApp Manager, then <Ui>Account tools</Ui>,{' '}
              <Ui>Phone numbers</Ui>, the number and <Ui>Two-step verification</Ui>. No such tab means there is no PIN.
            </li>
          </List>
          <p>
            More: <GuideLink slug="setup-problems" hash="number-and-code" />.
          </p>
        </Problem>
        <Problem title="Meta says the number is connected to another provider">
          <p>Disconnect it at that provider first, or use another number.</p>
        </Problem>
        <Problem title="Meta says the number is connected to the Meta Business Suite inbox or a Facebook Page">
          <p>Remove WhatsApp from that inbox or Page in Meta Business Suite, then try again.</p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Number free? Go on to <GuideLink slug="connect-whatsapp-number" />.
        </p>
      </GuideSection>
    </>
  )
}
