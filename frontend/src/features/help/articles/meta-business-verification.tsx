// Guide: Meta business verification. Source: Meta research topic 7 [O] (not needed to start; full
// control; Security Center steps and match options; time 10 minutes to 14 business days; accepted
// document types; rejection reasons; appeal) with India examples [S] given as "such as"; topic 8 [O]
// (limits 250 → 2,000 → …, shared across the portfolio, where to see them).
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function MetaBusinessVerification() {
  return (
    <>
      <GuideSection id="do-you-need-it">
        <p>
          Not to start. You can connect your number and send right away. Under Meta’s current rules, every new business can
          message up to 250 customers outside an open chat in a moving 24 hours; replies to customers who wrote to you in
          the last 24 hours don’t count.
        </p>
        <p>
          Verifying your business is one way to reach 2,000; sending 2,000 good-quality messages in 30 days is another.
          After that, Meta may raise it to 10,000, 100,000 and unlimited as your messages keep good quality. The limit is
          shared by every number in your business portfolio. Meta can still delay or refuse an increase. See{' '}
          <GuideLink slug="messaging-limit" />.
        </p>
        <p>
          See your current limit in {site.name} on the WhatsApp page, or in WhatsApp Manager under{' '}
          <Ui>Account tools</Ui>, <Ui>Messaging limits</Ui>.
        </p>
      </GuideSection>

      <GuideSection id="documents">
        <p>Meta asks for a document showing your business’s legal name, and sometimes its address or phone. It accepts:</p>
        <List>
          <li>a certificate of incorporation, business registration or licence;</li>
          <li>a tax document from the government;</li>
          <li>a business bank statement;</li>
          <li>a utility bill, for the address and phone number only.</li>
        </List>
        <p>
          In India that is often a GST certificate, a Udyam registration certificate, a shop and establishment certificate,
          or a certificate of incorporation. English and Hindi documents are accepted.
        </p>
        <Callout tone="important" title="Everything must match">
          <p>
            The legal name, address, phone and website you enter must match the document exactly. See{' '}
            <GuideLink slug="meta-business-details" />.
          </p>
        </Callout>
      </GuideSection>

      <GuideSection id="verify">
        <p>You need full control of the business portfolio.</p>
        <Steps label="Verify your business">
          <Step title={<>Open <Ui>Security Center</Ui> and press <Ui>Start verification</Ui></>} see="a form for your business details.">
            <p>
              In{' '}
              <TextLink href="https://business.facebook.com/" external>
                Meta Business Suite
              </TextLink>
              , open <Ui>Settings</Ui>, then <Ui>Security Center</Ui>.
            </p>
          </Step>
          <Step title="Enter your details exactly as on your documents" see="a list of businesses Meta found.">
            <p>Legal name, address, phone number and website.</p>
          </Step>
          <Step title="Pick your business" see="a request for a document, or a way to confirm.">
            <p>
              Choose your business from the list. If it isn’t there, choose <Ui>My business isn’t listed</Ui> or{' '}
              <Ui>None of these match</Ui>.
            </p>
          </Step>
          <Step title="Upload your documents and confirm" see={<>a confirmation, then <Ui>Done</Ui>.</>}>
            <p>
              Upload the document if Meta asks, then confirm by email, phone call, text, WhatsApp or your website’s domain,
              whichever Meta offers.
            </p>
          </Step>
        </Steps>
        <p>
          If Security Center says <Ui>Ineligible for verification</Ui>, there is nothing to do there now. Meta may offer it
          later.
        </p>
      </GuideSection>

      <GuideSection id="after">
        <p>
          Meta says a review takes from about 10 minutes to 14 working days. You see the result in Security Center. Until
          then, keep sending as usual.
        </p>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title="Verification was rejected">
          <p>
            Common reasons: details that don’t match the document, a website that doesn’t open or doesn’t use https, or a
            person who isn’t allowed to act for the business. Fix the reason, then appeal or apply again from Security
            Center.
          </p>
        </Problem>
        <Problem title="Meta asks you to confirm your identity">
          <p>Follow Meta’s request to upload a personal ID. It checks that you may act for the business.</p>
        </Problem>
        <Problem title={<>There is no <Ui>Start verification</Ui> button</>}>
          <p>You may not have full control of the portfolio. Ask a person who has it.</p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Something else stuck? See <GuideLink slug="setup-problems" />.
        </p>
      </GuideSection>
    </>
  )
}
