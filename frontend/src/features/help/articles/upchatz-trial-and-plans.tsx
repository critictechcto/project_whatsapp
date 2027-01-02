// Guide: the UpChatz trial and plans. All money facts come from trialCopy (trialSteps, trialOfPlan)
// and the public plans API, so the prerender reads without numbers. Labels from the dashboard:
// billing/TrialGate.tsx ("Start trial", owner only), TrialCheckoutDialog.tsx ("Start your trial",
// "Today", "Trial ends", "After the trial", "Pay …", "Your trial has started", "Done"),
// BillingPage.tsx ("See plans"), PlansPage.tsx ("Monthly", "Annual", "Choose {plan}"),
// BillingProfilePage.tsx ("Add your billing details to continue"), CheckoutTermsDialog.tsx
// ("Confirm your {plan} plan", "… and approve auto-pay"), CancelSubscriptionDialog.tsx and
// SubscriptionCard.tsx ("Cancel subscription", "When should it end?", "Keep subscription"),
// trial.ts upiNote (the UPI AutoPay limit is NPCI's, described without the amount).
import { plans, sectionHref, site } from '../../../config/site'
import { usePublicPrices } from '../../landing/lib/pricing'
import { trialOfPlan, trialSteps } from '../../landing/lib/trialCopy'
import { Callout } from '../components/Callout'
import { Figure } from '../components/Figure'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'
import { DashboardBanners } from '../illustrations/DashboardBanners'

export default function UpchatzTrialAndPlans() {
  const pricing = usePublicPrices()
  const prices = pricing.status === 'ready' ? pricing.prices : null
  const trial = prices?.trial ?? null
  const gstRate = prices?.gstRatePercent ?? 0

  return (
    <>
      <GuideSection id="how-it-works">
        <p>
          A new workspace can start with {trialOfPlan(trial, gstRate)}. Until it is paid, you can look around and connect your
          number, but nothing can be sent.
        </p>
        <dl className="divide-y divide-line-2 border-y border-line-2">
          {trialSteps(trial, gstRate).map((step) => (
            <div key={step.title} className="py-4">
              <dt className="font-semibold text-ink">{step.title}</dt>
              <dd className="mt-1">{step.body}</dd>
            </div>
          ))}
        </dl>
        <p>
          Plan prices: <TextLink href={sectionHref('pricing')}>plans and pricing</TextLink>. Meta’s message charges are
          separate and paid to Meta: see <GuideLink slug="meta-payment-method" />.
        </p>
      </GuideSection>

      <GuideSection id="start-trial">
        <p>Only the workspace owner can pay. Other members are asked to ask the owner.</p>
        <Steps label="Start the trial">
          <Step
            title={
              <>
                Press <Ui>Start trial</Ui>
              </>
            }
            see={<>a window titled <Ui>Start your …-day trial</Ui>, with the price, the end date and what it includes.</>}
          >
            <p>
              It is in the green strip at the top of every dashboard page (while your email isn’t confirmed yet, in the alerts
              list behind <Ui>and … more</Ui>), and on the Billing page.
            </p>
            <Figure source="upchatz" caption="The green trial strip at the top of the dashboard, with Start trial marked.">
              <DashboardBanners mark="start-trial" />
            </Figure>
          </Step>
          <Step
            title={
              <>
                Check the terms and press <Ui>Pay</Ui>
              </>
            }
            see="Razorpay’s payment window."
          >
            <p>
              <Ui>Today</Ui> shows what you pay once, <Ui>Trial ends</Ui> the end date, and <Ui>After the trial</Ui> says{' '}
              <Ui>No automatic charge after the trial</Ui>.
            </p>
          </Step>
          <Step title="Pay in Razorpay" see={<><Ui>Your trial has started</Ui>. Press <Ui>Done</Ui>.</>}>
            <p>Pay by UPI, card or another method Razorpay offers you.</p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="choose-plan">
        <p>Choose a plan during the trial or after it. The plans:</p>
        <List>
          {plans.map((plan) => (
            <li key={plan.id}>
              <strong className="font-semibold text-ink">{plan.name}</strong>: {plan.blurb}
            </li>
          ))}
        </List>
        <Steps label="Choose a plan">
          <Step title={<>Open <Ui>Billing</Ui> and press <Ui>See plans</Ui></>} see={<>the plans, with <Ui>Monthly</Ui> and <Ui>Annual</Ui>.</>}>
            <p>
              <Ui>Billing</Ui> is under <Ui>Workspace</Ui> in the dashboard menu.
            </p>
          </Step>
          <Step title={<>Pick monthly or annual, then <Ui>Choose</Ui> a plan</>} see={<>a window titled <Ui>Confirm your … plan</Ui>.</>}>
            <p>
              The first-month discount is for monthly plans. The first time, {site.name} may ask for your billing details:
              fill them in and save, then choose the plan again.
            </p>
          </Step>
          <Step title="Check the amounts and approve auto-pay" see="Razorpay’s window, then your plan as the current plan.">
            <p>
              The window shows what you pay today, the next charge and its date. Press the button to pay and approve
              auto-pay, then approve it in Razorpay.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="auto-pay">
        <p>
          Plans renew by auto-pay through Razorpay, each month or year, until you cancel. Razorpay shows the auto-pay
          methods available to you, such as UPI AutoPay or a card. Your bank or UPI app may ask you to approve charges.
        </p>
        <Callout tone="tip" title="Large amounts">
          <p>UPI AutoPay has an upper limit set by NPCI. Above it, {site.name} asks you to pay by card.</p>
        </Callout>
      </GuideSection>

      <GuideSection id="cancel">
        <Steps label="Cancel your plan">
          <Step title={<>Open <Ui>Billing</Ui> and press <Ui>Cancel subscription</Ui></>} see={<><Ui>When should it end?</Ui></>}>
            <p>Only the owner can cancel.</p>
          </Step>
          <Step title="Choose when it ends" see="the plan marked as cancelling, with its end date.">
            <p>
              Choose the end of the period you paid for, or immediately, then press <Ui>Cancel subscription</Ui>. Changed
              your mind? Press <Ui>Keep subscription</Ui>.
            </p>
          </Step>
        </Steps>
        <p>Your workspace, contacts and message history stay in place.</p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="first-message" />.
        </p>
      </GuideSection>
    </>
  )
}
