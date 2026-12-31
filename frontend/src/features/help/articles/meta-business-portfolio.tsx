// Guide: create or find a Meta business portfolio. Source: Meta research topic 2 [O] (create, edit
// name), topic 3 (portfolios can also be created in the signup window) and topic 9 errors [O].
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function MetaBusinessPortfolio() {
  return (
    <>
      <GuideSection id="before-you-start">
        <p>
          A business portfolio is your business at Meta. Your WhatsApp account lives inside it. Meta used to call it
          Business Manager.
        </p>
        <List>
          <li>Use a computer: Meta’s portfolio settings are easiest on a desktop browser.</li>
          <li>Have your Facebook account ready, with two-factor authentication on.</li>
          <li>Keep your business name and a business email address ready.</li>
        </List>
        <Callout tone="tip" title="You can skip this guide">
          <p>
            Meta’s signup window in {site.name} can create a portfolio for you while you connect your number. Create it here
            first if you want to fill in your details calmly.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="create-portfolio">
        <Steps label="Create a business portfolio">
          <Step title="Open Meta Business Suite" see="Meta Business Suite with Home at the top left.">
            <p>
              On a computer, open{' '}
              <TextLink href="https://business.facebook.com/" external>
                business.facebook.com
              </TextLink>{' '}
              and log in with your Facebook account.
            </p>
          </Step>
          <Step
            title={
              <>
                Choose <Ui>Create a business portfolio</Ui>
              </>
            }
            see="a form for the portfolio’s name and your details."
          >
            <p>
              Open the menu just below <Ui>Home</Ui>, at the top left, and choose <Ui>Create a business portfolio</Ui>.
            </p>
          </Step>
          <Step title="Fill in the form" see="the portfolio created, and an email from Meta.">
            <List>
              <li>The portfolio’s name: your business’s public name, without special characters.</li>
              <li>Your first and last name.</li>
              <li>A business email address.</li>
            </List>
            <p>
              Then press the button to create it. Meta’s screen may say <Ui>Create</Ui> or <Ui>Create portfolio</Ui>.
            </p>
          </Step>
          <Step title="Confirm the email from Meta" see="your new portfolio’s name in Meta Business Suite.">
            <p>Open the email Meta sends to the business address and confirm it.</p>
          </Step>
        </Steps>
        <p>
          Under Meta’s current rules, one person can create up to two portfolios. The person who creates one gets full
          control of it.
        </p>
        <Callout tone="warning" title="Don’t pay yet">
          <p>
            Don’t add money or a card to the new portfolio yet. Pay only when Meta asks while you connect your number, or
            after you connect it: <GuideLink slug="meta-payment-method" hash="before-you-start" />.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="already-have-one">
        <p>
          Use the portfolio you already have: you choose it in Meta’s window when you connect your number. To check that you
          can manage it, open <Ui>Settings</Ui> in Meta Business Suite, then <Ui>Business portfolio info</Ui> (it may be called Business
          portfolio information). If you see{' '}
          <Ui>Edit</Ui>, you have full control. If not, ask the person who has it to give you full control.
        </p>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="“You have reached the limit for the number of Businesses you can create at this time.”">
          <p>Use a portfolio you already have instead of creating a new one.</p>
        </Problem>
        <Problem title="“Your business portfolio requires two-factor authentication”">
          <p>
            Turn it on for your Facebook account: see <GuideLink slug="facebook-account" hash="two-factor" />.
          </p>
        </Problem>
        <Problem title="“You need full control of this business portfolio”">
          <p>Ask a person with full control of the portfolio to give it to you, or to do the setup.</p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="meta-business-details" />.
        </p>
      </GuideSection>
    </>
  )
}
