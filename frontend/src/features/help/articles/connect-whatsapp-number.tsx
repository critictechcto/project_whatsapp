// Guide: connect the number. UpChatz side quoted from the live code (after the connection fixes):
// whatsapp/WhatsAppPage.tsx (empty state, "Connect WhatsApp", admins only), whatsapp/ConnectWhatsAppDialog.tsx
// (its four-step list with the number first, "Continue with Facebook", the two closed-window messages,
// "Meta couldn't finish the signup" with Meta's message, error code and session ID, "Couldn't connect"
// with "Try again", "Signup isn't available right now", "WhatsApp is connected" and "Next: add a payment
// method with Meta", "Setup didn't finish" with Meta's own message), whatsapp/meta.ts (progress labels,
// "This number is already on WhatsApp" for 3441069/3441070/3441072). Meta side: the coordinator's notes
// (order: number, code, portfolio and account, permissions, a final button whose click returns the
// connection) and Meta research topic 3 [O] ("Continue to feature setup"; currency can't be changed).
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
          <li>
            Don’t pay Meta before you connect. Pay only when Meta asks while you connect, or afterwards for this number’s
            account, not anywhere else first: see <GuideLink slug="meta-payment-method" hash="before-you-start" />.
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
            see={<>a window titled <Ui>Connect WhatsApp</Ui> that says <Ui>A Facebook window opens where you:</Ui></>}
          >
            <p>
              Already have a number connected? The button is <Ui>Connect another number</Ui>, at the top of the page. The
              window lists Meta’s steps:
            </p>
            <List ordered>
              <li>“Log in to Facebook and continue.”</li>
              <li>“Enter your phone number and confirm it with a code sent by SMS or voice call.”</li>
              <li>“Choose or create your Meta Business portfolio and WhatsApp account.”</li>
              <li>“Check the permissions, then click the last button. Don’t close the window before that.”</li>
            </List>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Continue with Facebook</Ui>
              </>
            }
            see={<>Meta’s window open, while {site.name} shows <Ui>Finish the steps in the Facebook window.</Ui></>}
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
              Pick your business portfolio and{' '}
              <GuideLink slug="words-explained" hash="whatsapp-words">
                WhatsApp account
              </GuideLink>{' '}
              (on some screens: WhatsApp Business Account), or let Meta create them. If Meta asks for a display name, follow{' '}
              <GuideLink slug="whatsapp-display-name" />.
            </p>
            <Callout tone="tip" title="If Meta asks for a currency, choose Indian rupee (INR)">
              <p>Under Meta’s current rules it can’t be changed later.</p>
            </Callout>
          </Step>
          <Step title="Review the permissions" see={`what ${site.name} may access, then the last screen.`}>
            <p>{site.name} needs them to send and receive messages for you. Accept them to go on.</p>
          </Step>
          <Step
            title="Press the last button"
            see={<>Meta’s window close when you’re done, and {site.name} show <Ui>Connecting your account…</Ui></>}
          >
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
            Meta sends {site.name} the connection only when you press that last button. If the window closes before,{' '}
            {site.name} shows one of these, and nothing is connected:
          </p>
          <List>
            <li>
              <Ui>The Facebook window was closed before signup finished, so nothing was connected.</Ui>
            </li>
            <li>
              <Ui>
                Meta finished its part, but the window was closed too early, so your number isn’t connected to {site.name}{' '}
                yet. Open it again, choose the same business and number, and click the last button.
              </Ui>
            </li>
          </List>
          <p>
            Press <Ui>Continue with Facebook</Ui> and go through the window again to the end.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="after-connecting">
        <p>
          {site.name} then finishes the setup with Meta and ticks each step: <Ui>Signed in with Meta and chose your business</Ui>,{' '}
          <Ui>Connecting your WhatsApp Business Account</Ui>, <Ui>Registering your phone number with the Cloud API</Ui> and{' '}
          <Ui>Ready to send and receive messages</Ui>. You can close the {site.name} Connect WhatsApp window now: setup
          continues in the background.
        </p>
        <p>
          When it is done, you see <Ui>WhatsApp is connected</Ui> and your number followed by <Ui>is ready to use.</Ui> Meta
          may still be reviewing your display name. Press <Ui>Done</Ui>.
        </p>
        <Callout tone="important" title="Next: add a payment method with Meta">
          <p>
            {site.name} shows this reminder with an <Ui>Open WhatsApp Manager</Ui> button. Meta bills its message charges to
            your own account, so add a payment method now: <GuideLink slug="meta-payment-method" />. Add it to the Messaging account of
            this number, not to an ad account or another account.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="“This number is already on WhatsApp”">
          <p>
            {site.name} shows this when Meta refuses the number with error 3441069, 3441070 or 3441072: it is still active
            on WhatsApp or the WhatsApp Business app. See <GuideLink slug="number-already-on-whatsapp" />.
          </p>
        </Problem>
        <Problem title="“Meta couldn’t finish the signup”">
          <p>
            Meta showed an error in its own window. {site.name} shows <Ui>Meta’s message:</Ui> with Meta’s words, and the
            error code and session ID to send us if you need help. Fix what Meta says, then press <Ui>Try again</Ui>.
          </p>
        </Problem>
        <Problem title="“Setup didn’t finish”">
          <p>
            Meta’s window worked, but Meta refused the number afterwards. {site.name} shows Meta’s message under it. A common
            reason is an old two-step verification PIN on the number: {site.name} then asks for it. Enter the PIN and press{' '}
            <Ui>Register with this PIN</Ui>, or turn the PIN off and press <Ui>Retry without a PIN</Ui>. See{' '}
            <GuideLink slug="setup-problems" hash="number-and-code" />.
          </p>
        </Problem>
        <Problem title="“Couldn’t connect”">
          <p>
            {site.name} shows the reason under it. Fix what it says, then press <Ui>Try again</Ui>. If your plan’s number
            limit is reached, <Ui>See plans</Ui> shows the plans with more numbers.
          </p>
        </Problem>
        <Problem title="“Signup isn’t available right now”">
          <p>
            {site.name} couldn’t start Meta’s signup at that moment. Reload the page and try again later. If it keeps
            happening, write to us.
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
