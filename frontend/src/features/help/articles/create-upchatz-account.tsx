// Guide: create your UpChatz account and confirm your email.
// Written from the dashboard code, with every button and field named as the product names it:
// auth/RegisterPage.tsx, workspaces/CreateWorkspacePage.tsx, onboarding/WelcomeFlow.tsx,
// shell/EmailVerificationBanner.tsx, auth/EmailVerificationNotice.tsx, auth/VerifyEmailPage.tsx,
// auth/LoginPage.tsx and ForgotPasswordPage.tsx, billing/TrialGate.tsx (TrialBanner), and the paid
// trial's rules (docs/contracts/billing-paid-trial.md, "Before paying"). The trial's price and length
// come only from the public plans API; until it answers the sentences read without numbers.
import type { ReactNode } from 'react'
import { site } from '../../../config/site'
import { usePublicPrices } from '../../landing/lib/pricing'
import { TRIAL_CTA, trialOfPlan } from '../../landing/lib/trialCopy'
import { Callout } from '../components/Callout'
import { Figure } from '../components/Figure'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'
import { DashboardBanners } from '../illustrations/DashboardBanners'
import { SignUpScreen } from '../illustrations/SignUpScreen'

function Problem({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="font-display text-[1.1rem] font-semibold leading-snug tracking-[-0.01em] text-ink">{title}</h3>
      <div className="mt-1.5 space-y-3">{children}</div>
    </div>
  )
}

export default function CreateUpchatzAccount() {
  const pricing = usePublicPrices()
  const prices = pricing.status === 'ready' ? pricing.prices : null
  const trialOffer = trialOfPlan(prices?.trial ?? null, prices?.gstRatePercent ?? 0)

  return (
    <>
      <GuideSection id="before-you-start">
        <p>You need two things:</p>
        <List>
          <li>An email address you can open now. {site.name} sends a link to it to check that it is yours.</li>
          <li>A few minutes. Your WhatsApp number comes later, in its own guides.</li>
        </List>
        <p>
          Nothing is charged when you sign up. A <Ui>workspace</Ui> is the place in {site.name} for one business: its
          WhatsApp numbers, contacts, templates and team. Not sure what a word means? See{' '}
          <GuideLink slug="words-explained" />.
        </p>
      </GuideSection>

      <GuideSection id="create-account">
        <Steps label="Create your account">
          <Step
            title="Open the sign-up page"
            see={
              <>
                a page titled <Ui>Create your account</Ui>.
              </>
            }
          >
            <p>
              On {site.domain}, press <Ui>{TRIAL_CTA}</Ui> at the top of the page. On a phone, open the menu first. Or go
              straight to the <TextLink href={site.links.signup}>sign-up page</TextLink>.
            </p>
          </Step>

          <Step title="Fill in your details">
            <List>
              <li>
                <Ui>Your name</Ui>: your own name, not the business name.
              </li>
              <li>
                <Ui>Work email</Ui>: the address you will log in with. Use one you can open now.
              </li>
              <li>
                <Ui>Password</Ui>: at least 8 characters. The eye button at the end of the box shows what you typed.
              </li>
            </List>
            <Callout tone="tip" title="Use a password you don’t use anywhere else">
              <p>Your workspace will hold your customers’ chats and numbers.</p>
            </Callout>
          </Step>

          <Step
            title={
              <>
                Press <Ui>Create account</Ui>
              </>
            }
            see={
              <>
                a page titled <Ui>Set up your workspace</Ui>. If a message appears under a field instead, see{' '}
                <TextLink href="#problems">If something doesn’t work</TextLink>.
              </>
            }
          >
            <Figure source="upchatz" caption="The sign-up page, filled in. The button to press is marked.">
              <SignUpScreen />
            </Figure>
          </Step>

          <Step
            title="Name your workspace"
            see={
              <>
                a welcome screen that says <Ui>Welcome to {site.name}</Ui>, with your first name.
              </>
            }
          >
            <List>
              <li>
                <Ui>Business name</Ui>: for example Sharma Sweets. It is shown to your team, not to customers.
              </li>
              <li>
                <Ui>Time zone</Ui>: India’s time zone (Asia/Kolkata) is already chosen. {site.name} uses it to schedule
                campaigns and show dates.
              </li>
            </List>
            <p>
              Then press <Ui>Create workspace</Ui>.
            </p>
          </Step>

          <Step
            title="Go through the welcome screens"
            see={
              <>
                your dashboard’s <Ui>Home</Ui> page, with your setup steps in order.
              </>
            }
          >
            <List ordered>
              <li>
                Press <Ui>Get started</Ui>.
              </li>
              <li>
                Under <Ui>What do you want to do first?</Ui> choose one or more: <Ui>Sell products on WhatsApp</Ui>,{' '}
                <Ui>Send offers and updates</Ui> or <Ui>Reply to customers faster</Ui>. Then press <Ui>Continue</Ui>.
              </li>
              <li>
                <Ui>Your plan</Ui> lists the setup steps that wait for you on Home. Press <Ui>Take a quick tour</Ui>, or{' '}
                <Ui>Skip</Ui> at the top to go straight to the dashboard.
              </li>
            </List>
            <p>You can change your choice later in Settings.</p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="confirm-email">
        <p>
          Right after you sign up, {site.name} sends an email to your work email address. Opening its link shows that the
          address is yours.
        </p>
        <Steps label="Confirm your email">
          <Step
            title="Open the email from UpChatz"
            see={
              <>
                a button labelled <Ui>Confirm email</Ui>.
              </>
            }
          >
            <p>
              Its subject is <Ui>Confirm your email for {site.name}</Ui>.
            </p>
          </Step>

          <Step
            title={
              <>
                Press <Ui>Confirm email</Ui>
              </>
            }
            see={
              <>
                a page titled <Ui>Email confirmed</Ui>.
              </>
            }
          >
            <p>The link opens {site.name} in your browser. It works on a phone too.</p>
          </Step>

          <Step
            title="Go back to your dashboard"
            see={
              <>
                no yellow <Ui>Confirm your email</Ui> strip at the top of the dashboard any more.
              </>
            }
          >
            <p>
              Press <Ui>Go to the dashboard</Ui>. If you opened the link in another browser or on another device, the
              button is <Ui>Log in</Ui> instead: log in with your work email and password.
            </p>
          </Step>
        </Steps>

        <Callout tone="tip" title="No email after a few minutes?">
          <p>
            Check your spam or promotions folder. Then press <Ui>Resend email</Ui> in the yellow strip at the top of the
            dashboard. You can send it again once a minute.
          </p>
        </Callout>
        <Figure
          source="upchatz"
          caption="The top of the dashboard before you confirm your email: the yellow strip with Resend email, and the green trial strip below it."
        >
          <DashboardBanners mark="resend-email" />
        </Figure>
        <Callout tone="important" title="You may need a confirmed email to connect WhatsApp">
          <p>
            {site.name} may ask for a confirmed email before you connect a WhatsApp number, send a campaign or invite
            teammates. The screen then says <Ui>Confirm your email to</Ui> and what you were doing, with the buttons{' '}
            <Ui>Resend email</Ui> and <Ui>I’ve confirmed it</Ui>. Confirming now saves that stop.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="before-the-trial">
        <p>Your new workspace starts without a paid plan. Until you start the trial, you can:</p>
        <List>
          <li>look around the dashboard and its pages;</li>
          <li>
            connect your WhatsApp number: see <GuideLink slug="connect-whatsapp-number" />.
          </li>
        </List>
        <p>Nothing can be sent until then: no messages, replies or campaigns, and your WhatsApp store stays off.</p>
        <p>
          When you are ready to send, start {trialOffer}: one payment, with no automatic charge after it. Press{' '}
          <Ui>Start trial</Ui> in the green strip at the top of the dashboard.
        </p>
        <Figure source="upchatz" caption="The green strip shows on every dashboard page until the trial or a plan is paid.">
          <DashboardBanners mark="start-trial" />
        </Figure>
        <Callout tone="important" title="Only the workspace owner can start the trial">
          <p>
            That is you, if you created the workspace. Teammates you invite are asked to ask the owner. How the trial,
            the first month after it and auto-pay work: <GuideLink slug="upchatz-trial-and-plans" />.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="“An account with this email already exists.”">
          <p>
            You signed up before with this address. <TextLink href={site.links.login}>Log in</TextLink> instead. If you
            forgot your password, press <Ui>Forgot password?</Ui> on the Log in page, enter your email and press{' '}
            <Ui>Send reset link</Ui>.
          </p>
        </Problem>
        <Problem title="The password is not accepted">
          <p>
            Use at least 8 characters. {site.name} also refuses passwords that are very common, made only of numbers, or
            too close to your name or email address.
          </p>
        </Problem>
        <Problem title="The confirmation email doesn’t arrive">
          <p>
            Check your spam folder, then press <Ui>Resend email</Ui> at the top of the dashboard. Still nothing? Write to{' '}
            <TextLink href={`mailto:${site.email.support}`}>{site.email.support}</TextLink> from the same address.
          </p>
        </Problem>
        <Problem title="“This link is invalid or has expired”">
          <p>
            Confirmation links stop working after a few days. Press{' '}
            <Ui>Send a new link</Ui> on that page (log in first if it asks you to), then open the new email.
          </p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>Your account is ready. Next:</p>
        <List>
          <li>
            <GuideLink slug="how-setup-works" /> shows the whole path to your first message.
          </li>
          <li>
            <GuideLink slug="words-explained" /> explains the words you will meet while connecting WhatsApp.
          </li>
          <li>
            Then start connecting your number: <GuideLink slug="facebook-account" />.
          </li>
        </List>
      </GuideSection>
    </>
  )
}
