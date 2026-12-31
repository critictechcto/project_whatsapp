// Guide: a payment method at Meta. Sources: the coordinator's notes (explain UPI prepaid and card; the
// choice is permanent per Messaging account; some report Indian cards failing; promise neither works)
// and Meta research topic 6: card routes, Visa/Mastercard credit, no Amex/PayPal [O]; debit and RuPay
// [NC] (not mentioned as accepted); UPI prepaid in the billing hub, INR only, balance covers charges
// plus GST, not shared between accounts [O]; its button label and minimum are [NC] ("look for…");
// card error messages and Meta's direct-support path [O]. UpChatz's
// Home step "Add a payment method in WhatsApp Manager" with "Mark as done" (home/HomePage.tsx).
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { Figure } from '../components/Figure'
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'
import { MetaPaymentScreen } from '../illustrations/ConnectScreens'

export default function MetaPaymentMethod() {
  return (
    <>
      <GuideSection id="before-you-start">
        <p>
          Meta bills its message charges to your own{' '}
          <GuideLink slug="words-explained" hash="whatsapp-words">
            Messaging account
          </GuideLink>{' '}
          at Meta (on some screens: WhatsApp Business Account). You add the payment method yourself, at Meta: {site.name}{' '}
          can’t do it for you and never sees it.
        </p>
        <List>
          <li>
            Connect your number first: <GuideLink slug="connect-whatsapp-number" />.
          </li>
          <li>You need to be an admin of the business portfolio at Meta.</li>
          <li>Use a computer: Meta’s billing pages are easiest there.</li>
        </List>
        <Callout tone="warning" title="Don’t pay before you connect">
          <p>
            Pay Meta only when Meta asks while you connect your number, or after you connect it, for the Messaging account of
            that number as shown below. Don’t add money anywhere else first, such as an ad account or right after you
            create a business portfolio. Under Meta’s current rules, prepaid money belongs to one account and isn’t shared
            with your other accounts.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="choose-upi-or-card">
        <p>In India, Meta offers two ways to pay for WhatsApp messages:</p>
        <List>
          <li>
            <strong className="font-semibold text-ink">UPI prepaid:</strong> you add money in advance by UPI, and Meta
            takes its charges from that balance. Rupees only.
          </li>
          <li>
            <strong className="font-semibold text-ink">Card:</strong> Meta charges a Visa or Mastercard credit card. Meta
            doesn’t take American Express or PayPal. Meta’s pages name Visa and Mastercard credit cards; they don’t say
            clearly whether debit or RuPay cards work.
          </li>
        </List>
        <Callout tone="warning" title="The choice is permanent">
          <p>
            Under Meta’s current rules, the choice between UPI and card can’t be changed later for the same Messaging
            account. Switching needs a new account, so decide before you add one.
          </p>
        </Callout>
        <p>
          Bill in Indian rupees (INR). Under Meta’s current rules, from 1 January 2027 Meta stops delivering messages from
          Messaging accounts of businesses in India that aren’t billed in rupees.
        </p>
        <p>
          Some businesses report that Meta wouldn’t save their Indian card. Others use UPI prepaid to avoid this. We can’t
          promise that either one works for your account: if one fails, see the problems below or contact Meta.
        </p>
      </GuideSection>

      <GuideSection id="add-card">
        <Steps label="Add a card">
          <Step title="Open WhatsApp Manager" see={<>the <Ui>Overview</Ui> page.</>}>
            <p>
              Open{' '}
              <TextLink href="https://business.facebook.com/wa/manage/home/" external>
                WhatsApp Manager
              </TextLink>{' '}
              and choose your business if Meta asks.
            </p>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Add payment method</Ui>
              </>
            }
            see="a form for your card."
          >
            <Figure source="meta" caption="WhatsApp Manager’s overview, with Add payment method marked.">
              <MetaPaymentScreen />
            </Figure>
            <p>
              You can also go through Meta Business Suite: <Ui>Settings</Ui>, <Ui>Billing &amp; payments</Ui>,{' '}
              <Ui>Messaging accounts</Ui>, then <Ui>Add payment method</Ui>.
            </p>
          </Step>
          <Step title="Enter the card and your business details" see="your card listed as the payment method.">
            <p>
              Fill in the card, then your business information, saving each with <Ui>Save</Ui>. Your bank may ask you to
              approve with a one-time password.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="add-upi">
        <Steps label="Add funds by UPI">
          <Step title="Open Meta’s billing accounts" see="your Messaging account in the list.">
            <p>
              Open{' '}
              <TextLink href="https://business.facebook.com/billing_hub/accounts/" external>
                Meta’s billing hub
              </TextLink>{' '}
              and choose the{' '}
              <GuideLink slug="words-explained" hash="whatsapp-words">
                Messaging account
              </GuideLink>{' '}
              of your WhatsApp number (on some screens: WhatsApp Business Account).
            </p>
          </Step>
          <Step title="Add funds by UPI" see={<>the amount under <Ui>Available funds</Ui>.</>}>
            <p>
              Look for the option to add funds, choose UPI, enter an amount and pay from your UPI app. If there is a
              minimum amount, Meta shows it there.
            </p>
          </Step>
        </Steps>
        <Callout tone="tip" title="Keep the balance topped up">
          <p>
            The balance must cover Meta’s charges plus GST, and it isn’t shared between accounts. When it runs out, Meta
            may stop delivering your messages. Under Meta’s current rules, Meta charges only for messages that are
            delivered, not for messages that fail: <GuideLink slug="message-not-delivered" />.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="without-payment">
        <p>
          Without a working payment method, Meta may stop delivering your messages, and under some of Meta’s rules replies
          too.
        </p>
        <p>
          In {site.name}, the Home step <Ui>Add a payment method in WhatsApp Manager</Ui> can’t check Meta for you: press{' '}
          <Ui>Mark as done</Ui> once you have added it.
        </p>
      </GuideSection>

      <GuideSection id="paid-twice">
        <p>
          Meta asked you to pay again, or you paid and can’t see the money? The first payment may have gone to another
          account, such as an ad account or an account in another business portfolio. Check like this:
        </p>
        <List ordered>
          <li>
            Open{' '}
            <TextLink href="https://business.facebook.com/billing_hub/accounts/" external>
              Meta’s billing hub
            </TextLink>{' '}
            and its <Ui>Accounts</Ui> list.
          </li>
          <li>Check that the right business portfolio is selected. If you have more than one, check each of them.</li>
          <li>Open every account in the list: your WhatsApp Messaging accounts and your ad accounts.</li>
          <li>
            In each one, look at <Ui>Available funds</Ui> and the list of payments.
          </li>
          <li>Keep the receipt from your UPI app, with the UPI transaction number.</li>
          <li>
            If you still can’t find the money, contact{' '}
            <TextLink href="https://business.facebook.com/direct-support/" external>
              Meta’s direct support
            </TextLink>{' '}
            about billing, and give them the UPI transaction number, the amount and the date.
          </li>
        </List>
        <p>
          Meta’s pages don’t describe refunds, or moving money from one account to another. Only Meta can say what is
          possible for your payment, and {site.name} can’t see or move money in your Meta accounts.
        </p>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="The card “hasn’t been verified”">
          <p>Approve the bank’s one-time password again, call your bank, or use another card.</p>
        </Problem>
        <Problem title="“Couldn’t save payment method”">
          <p>The card may already be used on the most accounts Meta allows. Use another card, or UPI on a new account.</p>
        </Problem>
        <Problem title="“Something went wrong”">
          <p>Try again in a few days, or use another card.</p>
        </Problem>
        <Problem title="Messages fail with a payment error">
          <p>Check the payment method or balance, and that the account is billed in rupees.</p>
        </Problem>
        <p>
          Meta’s billing support:{' '}
          <TextLink href="https://business.facebook.com/direct-support/" external>
            business.facebook.com/direct-support
          </TextLink>
          . Choose to ask a question about billing.
        </p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="upchatz-trial-and-plans" />.
        </p>
      </GuideSection>
    </>
  )
}
