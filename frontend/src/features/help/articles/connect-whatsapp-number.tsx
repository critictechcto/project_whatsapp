// Guide: connect the number. UpChatz side from the code: whatsapp/WhatsAppPage.tsx (empty state,
// "Connect WhatsApp", admins only), whatsapp/ConnectWhatsAppDialog.tsx ("Continue with Facebook", the
// closed-window message, the progress steps and "WhatsApp is connected", "Setup didn't finish"),
// whatsapp/meta.ts (progress labels), auth/EmailVerificationNotice.tsx. Meta side: the coordinator's
// notes (order: number, code, portfolio and account, permissions, a final button; the click on that
// button returns the connection code; 3441070/3441072 = number active on WhatsApp) and Meta research
// topic 3 [O] (success screen "Continue to feature setup") and topic 9 errors [O].
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { Figure } from '../components/Figure'
import { GuideLink, GuideSection, List, Problem, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'
import { ConnectDialogScreen, MetaSignupWindow } from '../illustrations/ConnectScreens'

export default function ConnectWhatsappNumber() {
  return (
    <>
      <GuideSection id="before-you-start">
        <List>
          <li>
            Use a computer if you can, and allow pop-ups for {site.name}: Meta’s window opens as a pop-up.
          </li>
          <li>Have your Facebook login and the phone with your number nearby, for the code.</li>
          <li>
            The number must not be on WhatsApp or the WhatsApp Business app: see{' '}
            <GuideLink slug="number-already-on-whatsapp" />.
          </li>
          <li>You must be the workspace owner or an admin. Other roles can see the page but not connect.</li>
          <li>
            {site.name} may ask you to confirm your email first: see{' '}
            <GuideLink slug="create-upchatz-account" hash="confirm-email" />.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="open-connect">
        <Steps label="Open Connect WhatsApp">
          <Step title="Open the WhatsApp page" see={<>a page titled <Ui>WhatsApp</Ui> with <Ui>Connect your WhatsApp number</Ui>.</>}>
            <p>
              In the {site.name} dashboard menu, open <Ui>Workspace</Ui>, then <Ui>WhatsApp</Ui>.
            </p>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Connect WhatsApp</Ui>
              </>
            }
            see={<>a window titled <Ui>Connect WhatsApp</Ui>.</>}
          >
            <p>
              Already have a number connected? The button is <Ui>Connect another number</Ui>, at the top of the page.
            </p>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Continue with Facebook</Ui>
              </>
            }
            see={<>Meta’s window open, and <Ui>Finish the steps in the Facebook window.</Ui> in {site.name}.</>}
          >
            <Figure source="upchatz" caption="The Connect WhatsApp window in UpChatz. The button to press is marked.">
              <ConnectDialogScreen />
            </Figure>
            <p>
              Nothing opens? Your browser may have blocked the pop-up: allow pop-ups for {site.name} and press it again.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="meta-window">
        <p>
          Log in with your Facebook account if Meta asks. Meta decides the order of its screens; at the time of writing it
          asks for these, one after the other.
        </p>
        <Steps label="Meta’s signup window">
          <Step title="Add your phone number" see="a choice of SMS or phone call for the code.">
            <p>Enter the number with its country code, India +91. Choose a phone call for a landline.</p>
          </Step>
          <Step title="Enter the code" see="the next screen, about your business.">
            <p>Type the code Meta sends to the number. Don’t ask for new codes again and again: Meta makes you wait.</p>
          </Step>
          <Step title="Choose your business portfolio and account" see="your business and WhatsApp account selected.">
            <p>
              Pick your business portfolio and WhatsApp account, or let Meta create them. If Meta asks for a display name,
              follow <GuideLink slug="whatsapp-display-name" />.
            </p>
          </Step>
          <Step title="Review the permissions" see={`what ${site.name} may access, then the last screen.`}>
            <p>{site.name} needs them to send and receive messages for you. Accept them to go on.</p>
          </Step>
          <Step title="Press the last button" see={<>Meta’s window close by itself, and <Ui>Connecting your account…</Ui> in {site.name}.</>}>
            <p>
              On Meta’s last screen, press its button: in Meta’s documentation it is called{' '}
              <Ui>Continue to feature setup</Ui>.
            </p>
            <Figure source="meta" caption="Meta’s last screen. Press its button; don’t close the window.">
              <MetaSignupWindow />
            </Figure>
          </Step>
        </Steps>
        <Callout tone="warning" title="Don’t close Meta’s window early">
          <p>
            Meta sends {site.name} the connection only when you press that last button. If you close the window before,{' '}
            {site.name} shows <Ui>The Facebook window was closed before signup finished, so nothing was connected.</Ui> Press{' '}
            <Ui>Continue with Facebook</Ui> and go through the window again.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="after-connecting">
        <p>
          {site.name} then finishes the setup with Meta and ticks each step: <Ui>Signed in with Meta and chose your business</Ui>,{' '}
          <Ui>Connecting your WhatsApp Business Account</Ui>, <Ui>Registering your phone number with the Cloud API</Ui> and{' '}
          <Ui>Ready to send and receive messages</Ui>. You can close the window: setup continues in the background.
        </p>
        <p>
          When it is done, you see <Ui>WhatsApp is connected</Ui>, with your number. Press <Ui>Done</Ui>. Meta may still be
          reviewing your display name.
        </p>
        <Callout tone="important" title="Next, add a payment method at Meta">
          <p>
            Meta bills its message charges to your own account, so add a payment method now:{' '}
            <GuideLink slug="meta-payment-method" />.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="Meta says the number is already on WhatsApp">
          <p>
            Messages such as error 3441069, 3441070 or 3441072 mean the number is still active on WhatsApp or the
            WhatsApp Business app. See <GuideLink slug="number-already-on-whatsapp" />.
          </p>
        </Problem>
        <Problem title="“Setup didn’t finish”">
          <p>
            {site.name} shows Meta’s reason under it. A common one is an old two-step verification PIN on the number (Meta
            error 133005): see <GuideLink slug="setup-problems" hash="number-and-code" />. Then press{' '}
            <Ui>Start again</Ui>.
          </p>
        </Problem>
        <Problem title="“Couldn’t load Facebook’s signup window”">
          <p>
            A browser setting or an ad blocker is blocking Facebook’s script (connect.facebook.net). Allow it for{' '}
            {site.name}, then reload the page.
          </p>
        </Problem>
        <Problem title="The code doesn’t arrive">
          <p>
            Check the number and the signal, or choose a phone call instead of SMS. If Meta says you asked for too many
            codes, wait the time it shows.
          </p>
        </Problem>
        <p>
          More: <GuideLink slug="setup-problems" />.
        </p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="meta-payment-method" />. Then <GuideLink slug="whatsapp-display-name" /> explains Meta’s
          review of your business name.
        </p>
      </GuideSection>
    </>
  )
}
