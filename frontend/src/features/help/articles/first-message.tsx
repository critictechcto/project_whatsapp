// Guide: the first message. From the dashboard: inbox/components/Composer.tsx ("Type a reply", the send
// button, "Window open", "24h window closed", the closed-window notice, "Send template", "Start your
// trial to send messages"), inbox/components/ConversationList.tsx and StartConversationDialog.tsx
// ("New conversation"), templates/TemplateBuilderPage.tsx ("New template"), whatsapp/WhatsAppPage.tsx.
// Meta: research topic 8 (service window, free service messages through metaFees) and topic 9 errors
// [O] (131047, 131042).
import { metaFees, site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { Figure } from '../components/Figure'
import { GuideLink, GuideSection, List, Problem, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'
import { InboxClosedWindowScreen } from '../illustrations/InboxScreen'

export default function FirstMessage() {
  return (
    <>
      <GuideSection id="before-you-start">
        <List>
          <li>
            Your number shows <Ui>Connected</Ui> on the WhatsApp page: <GuideLink slug="connect-whatsapp-number" />.
          </li>
          <li>
            Your trial or plan is paid: <GuideLink slug="upchatz-trial-and-plans" />. Until then the reply box says{' '}
            <Ui>Start your trial to send messages</Ui>.
          </li>
          <li>
            A payment method is added at Meta: <GuideLink slug="meta-payment-method" />.
          </li>
          <li>Another phone with WhatsApp, such as your personal one, to play the customer.</li>
        </List>
      </GuideSection>

      <GuideSection id="test-message">
        <Steps label="Send yourself a test message">
          <Step title="Message your business number from another phone" see="your message sent, with ticks, on that phone.">
            <p>
              On your personal WhatsApp, start a chat with your business number and send “Hi”. To find it, save the number in
              your phone’s contacts with +91 in front, or open wa.me/91 followed by the ten digits in your phone’s browser.
            </p>
          </Step>
          <Step title={<>Open the <Ui>Inbox</Ui> in {site.name}</>} see="a new conversation with your “Hi” at the top of the list.">
            <p>It usually arrives within seconds. Open the conversation.</p>
          </Step>
          <Step title="Reply" see="your reply on the other phone.">
            <p>
              Type in <Ui>Type a reply</Ui> and press Enter, or the send button. Shift and Enter start a new line.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="service-window">
        <p>
          When a customer writes to you, you can reply freely for 24 hours. {site.name} shows the time left as{' '}
          <Ui>Window open</Ui> above the reply box. {metaFees.serviceWindow}
        </p>
        <p>
          After 24 hours it says <Ui>24h window closed</Ui>, and WhatsApp only allows approved templates until the customer
          writes again.
        </p>
        <Figure source="upchatz" caption="A conversation after the 24-hour window closed. Send template is marked.">
          <InboxClosedWindowScreen />
        </Figure>
      </GuideSection>

      <GuideSection id="templates">
        <p>
          A template is a message Meta approves in advance. You need one to message someone who hasn’t written to you in the
          last 24 hours, or to start a new conversation.
        </p>
        <Steps label="Start a conversation with a template">
          <Step title={<>Create a template in <Ui>Templates</Ui></>} see="your template waiting for Meta’s approval.">
            <p>
              Under <Ui>Marketing</Ui> in the dashboard menu, open <Ui>Templates</Ui> and create a <Ui>New template</Ui>.
              Meta reviews it, usually quickly, and {site.name} shows when Meta has approved it.
            </p>
          </Step>
          <Step title="Send it" see="the template in the conversation, then the customer’s reply.">
            <p>
              In a closed conversation press <Ui>Send template</Ui>. To write to someone new, press{' '}
              <Ui>New conversation</Ui> in the Inbox.
            </p>
          </Step>
        </Steps>
        <Callout tone="important" title="Only message people who agreed">
          <p>
            Send marketing messages only to customers who opted in. Messages to people who didn’t can lead to blocks and
            reports, which lower your number’s quality rating.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="The test message doesn’t reach the Inbox">
          <p>
            Check that the number shows <Ui>Connected</Ui> on the WhatsApp page, and that you messaged the right number.
            Then send another message.
          </p>
        </Problem>
        <Problem title="The reply box says Start your trial to send messages">
          <p>
            Nothing can be sent until the trial or a plan is paid: <GuideLink slug="upchatz-trial-and-plans" />.
          </p>
        </Problem>
        <Problem title="A message fails with a payment error">
          <p>
            Meta couldn’t charge your account (Meta error 131042). Check your payment method or UPI balance:{' '}
            <GuideLink slug="meta-payment-method" />.
          </p>
        </Problem>
        <Problem title="A message fails because more than 24 hours have passed">
          <p>Meta error 131047: the window is closed. Send a template instead.</p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          You’re set up. To raise your sending limits, see <GuideLink slug="meta-business-verification" />.
        </p>
      </GuideSection>
    </>
  )
}
