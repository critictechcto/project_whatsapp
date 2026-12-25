// Guide: prepare a Facebook account. Source: Meta research topic 1. Facebook's sign-up labels are
// [NC] (only translated summaries were read), so that part is described generally. The two-factor
// link is Meta's own [O]; the menu path to it is [S], so the guide gives the link and describes the
// rest. The signup errors table is [O] (Embedded Signup errors page).
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Callout } from '../components/Callout'
import { Step, Steps } from '../components/Steps'

const TWO_FACTOR_URL = 'https://accountscenter.facebook.com/password_and_security/two_factor/'

export default function FacebookAccount() {
  return (
    <>
      <GuideSection id="before-you-start">
        <p>
          You log in to Meta with a personal Facebook account when you connect WhatsApp. Customers never see it: it only
          lets you manage your business at Meta.
        </p>
        <List>
          <li>Already have an account you use? Keep it, and turn on two-factor authentication below.</li>
          <li>No account yet? Create one in your own name. You must be at least 13.</li>
        </List>
        <Callout tone="warning" title="Use your own, real account">
          <p>
            Meta may block a brand-new or fake-looking account from managing a business. An account you have used for a
            while works best.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="create-account">
        <Steps label="Create a Facebook account">
          <Step title="Open facebook.com" see="Facebook’s sign-up form.">
            <p>
              On <TextLink href="https://www.facebook.com/" external>facebook.com</TextLink>, choose the option to create a
              new account.
            </p>
          </Step>
          <Step title="Fill in the form" see="a request for the code Facebook sent you.">
            <p>
              Enter your name, mobile number or email, a new password, your date of birth and gender, then submit the form.
            </p>
          </Step>
          <Step title="Confirm your mobile number or email" see="your new Facebook account, logged in.">
            <p>Enter the code Facebook sends to your phone or email.</p>
          </Step>
        </Steps>
        <p>The screens may change. If they ask for something else, follow them: you only need a working account.</p>
      </GuideSection>

      <GuideSection id="two-factor">
        <p>
          Two-factor authentication asks for a second check, such as a code, each time someone logs in on a new device.
          Meta may require it for business portfolios.
        </p>
        <Steps label="Turn on two-factor authentication">
          <Step title="Open Meta’s two-factor authentication page" see="a list of your accounts.">
            <p>
              Log in to Facebook, then open{' '}
              <TextLink href={TWO_FACTOR_URL} external>
                two-factor authentication in Accounts Center
              </TextLink>
              . On the Facebook app, look for it under Accounts Center, in password and security.
            </p>
          </Step>
          <Step title="Choose your account and a method" see="a confirmation that two-factor authentication is on.">
            <p>Pick an authentication app, an SMS code or a security key, and follow the steps.</p>
          </Step>
          <Step title="Save your recovery codes" see="the codes stored somewhere safe, away from your phone.">
            <p>They let you in if you lose your phone.</p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="problems">
        <p>These messages can appear in Meta’s window when you connect your number.</p>
        <Problem title="“Your Facebook account is too new to create a business account.”">
          <p>Use an account you already use, or wait a few hours and use the new account normally before you try again.</p>
        </Problem>
        <Problem title="“Your business portfolio requires two-factor authentication”">
          <p>Turn on two-factor authentication (above), then try again.</p>
        </Problem>
        <Problem title="“There are limits on how often you can post, comment…”">
          <p>Meta has flagged the account as suspicious. Use another account that you use normally, or ask a colleague.</p>
        </Problem>
        <Problem title="The account is restricted from managing business assets">
          <p>
            Look in Meta’s <Ui>Business Support Home</Ui> for the reason and what to do, or ask a colleague with a working
            account to do the setup.
          </p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="meta-business-portfolio" />.
        </p>
      </GuideSection>
    </>
  )
}
