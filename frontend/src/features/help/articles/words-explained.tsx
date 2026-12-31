// Guide: the words of setup. Sources: Meta research ("Read first" 1 and 2, topics 2, 4, 5, 7, 8),
// config/site.ts (Meta Tech Provider wording, metaFees), and the dashboard for UpChatz's own words
// (workspaces/CreateWorkspacePage.tsx, onboarding/WelcomeFlow.tsx roleSummaries, inbox Composer).
import { metaFees, site } from '../../../config/site'
import { GuideLink, GuideSection, Term, Terms } from '../components/prose'

export default function WordsExplained() {
  return (
    <>
      <GuideSection id="meta-words">
        <Terms>
          <Term name="Meta">The company behind Facebook, Instagram and WhatsApp. You set up WhatsApp for business with Meta.</Term>
          <Term name="Meta Business Suite" also="business.facebook.com">
            Meta’s website for managing a business: its settings, people, billing and accounts.
          </Term>
          <Term name="Business portfolio" also="once called Business Manager">
            Your business at Meta. It holds your WhatsApp account, and the people who may manage it. See{' '}
            <GuideLink slug="meta-business-portfolio" />.
          </Term>
          <Term name="WhatsApp Manager">
            The part of Meta Business Suite for WhatsApp: your phone numbers, display name, messaging limits and payment
            method.
          </Term>
          <Term name="Embedded Signup">
            Meta’s own signup window. It opens from {site.name} when you press <strong className="font-semibold text-ink">Continue with Facebook</strong>, and it connects your number. See{' '}
            <GuideLink slug="connect-whatsapp-number" />.
          </Term>
          <Term name="Meta Tech Provider">
            {site.isMetaTechProvider
              ? `${site.name} is a Meta Tech Provider: it connects your business to the WhatsApp Business Platform through Meta’s own signup.`
              : `A company that connects businesses to the WhatsApp Business Platform through Meta’s own signup.`}
          </Term>
          <Term name="Business verification">
            Meta checks your business’s documents. It is not needed to start sending, and under Meta’s current rules it can
            raise your messaging limit. See <GuideLink slug="meta-business-verification" />.
          </Term>
        </Terms>
      </GuideSection>

      <GuideSection id="whatsapp-words">
        <Terms>
          <Term name="WhatsApp Business Platform" also="WhatsApp Business API, Cloud API">
            The official way for businesses to send and receive WhatsApp messages from software like {site.name}. It is
            separate from the WhatsApp and WhatsApp Business apps on your phone.
          </Term>
          <Term name="WhatsApp account and Messaging account" also="once one WhatsApp Business Account, or WABA">
            <p>
              Meta used to keep everything in one <em>WhatsApp Business Account</em>. It has split it in two: the{' '}
              <em>WhatsApp account</em> holds your phone number and profile, and the <em>Messaging account</em> holds your
              templates and billing. Meta Business Suite shows them as WhatsApp Accounts and Messaging Accounts.
            </p>
            <p>Where you see WhatsApp Business Account (WABA), it means these two together.</p>
          </Term>
          <Term name="Display name">
            The business name customers see in WhatsApp. Meta reviews it. See <GuideLink slug="whatsapp-display-name" />.
          </Term>
          <Term name="Verification code" also="OTP">
            The code Meta sends to your phone number by SMS or phone call, to check that the number is yours.
          </Term>
          <Term name="Two-step verification PIN">
            A six-digit PIN that protects a number on WhatsApp. An old PIN can stop a number from connecting. See{' '}
            <GuideLink slug="setup-problems" hash="number-and-code" />.
          </Term>
          <Term name="Template">
            A message written in advance and approved by Meta. You need one to start a conversation, or to write to
            someone more than 24 hours after their last message. See <GuideLink slug="first-message" hash="templates" />.
          </Term>
          <Term name="24-hour customer service window">
            When a customer writes to you, you can reply freely for 24 hours. After that, only templates can be sent until
            they write again. {metaFees.serviceWindow}
          </Term>
          <Term name="Messaging limit">
            Under Meta’s current rules, how many different customers your business portfolio can message outside an open
            chat in a moving 24 hours. Replies to customers who wrote to you in the last 24 hours don’t count. See{' '}
            <GuideLink slug="messaging-limit" />.
          </Term>
          <Term name="Quality rating">
            Meta’s rating of your number, from customer feedback such as blocks and reports. A low rating can lead Meta to
            limit your sending.
          </Term>
          <Term name="Opt-in">
            A customer’s agreement to receive messages from you, such as a tick box at checkout. Send marketing messages only
            to people who opted in.
          </Term>
        </Terms>
      </GuideSection>

      <GuideSection id="upchatz-words">
        <Terms>
          <Term name="Workspace">
            The place in {site.name} for one business: its WhatsApp numbers, contacts, templates and team.
          </Term>
          <Term name="Owner, admin, agent and viewer">
            <p>The roles of people in a workspace:</p>
            <p>
              The <em>owner</em> can do everything, including billing. An <em>admin</em> can connect numbers and manage
              templates, campaigns, the store and the team. An <em>agent</em> replies to customers in the inbox. A{' '}
              <em>viewer</em> can look, without sending or changing anything.
            </p>
          </Term>
          <Term name="Inbox">The shared list of customer chats in {site.name}, where your team reads and replies.</Term>
          <Term name="Paid trial">
            Your first paid period of {site.name}, paid once with no automatic charge after it. See{' '}
            <GuideLink slug="upchatz-trial-and-plans" />.
          </Term>
          <Term name="Auto-pay">
            A plan that renews by itself through Razorpay, each month or year, until you cancel.
          </Term>
        </Terms>
      </GuideSection>

      <GuideSection id="next">
        <p>
          See the whole path in <GuideLink slug="how-setup-works" />, or go on to{' '}
          <GuideLink slug="facebook-account" />.
        </p>
      </GuideSection>
    </>
  )
}
