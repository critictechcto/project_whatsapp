// Guide: business details in the portfolio. Source: Meta research topic 2: editing name and photo
// ("Settings → Business portfolio info → Edit → Save") is [O]; where legal name, phone, website and
// address are edited is [NC], so the guide says "look for"; changing them after verification means
// verifying again [O]. Topic 7 for what verification compares.
import { GuideLink, GuideSection, List, Problem, TextLink, Ui } from '../components/prose'
import { Callout } from '../components/Callout'
import { Step, Steps } from '../components/Steps'

export default function MetaBusinessDetails() {
  return (
    <>
      <GuideSection id="before-you-start">
        <p>
          Meta uses your business details, for example when you verify your business. Keep these ready, written exactly as on a business document such as your GST certificate:
        </p>
        <List>
          <li>the business’s legal name;</li>
          <li>its address and phone number;</li>
          <li>its website, if it has one, working and starting with https;</li>
          <li>an email address on the website’s domain, if you have one.</li>
        </List>
        <p>You need full control of the business portfolio to change them.</p>
      </GuideSection>

      <GuideSection id="edit-details">
        <Steps label="Add or edit your details">
          <Step title="Open your portfolio’s settings" see="your portfolio’s details.">
            <p>
              In{' '}
              <TextLink href="https://business.facebook.com/" external>
                Meta Business Suite
              </TextLink>
              , open <Ui>Settings</Ui>, then <Ui>Business portfolio info</Ui> (it may be called Business portfolio
              information).
            </p>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Edit</Ui>, change the details, then <Ui>Save</Ui>
              </>
            }
            see="the new details shown in your portfolio."
          >
            <p>Here you can change the portfolio’s name and picture.</p>
          </Step>
          <Step title="Find the legal name, address, phone and website" see="each detail matching your documents.">
            <p>
              Look in the same settings for the business information section. Meta has moved and renamed it over time, so
              the menu may be called something like business info.
            </p>
          </Step>
        </Steps>
      </GuideSection>

      <GuideSection id="match-documents">
        <p>
          Meta compares these details with your documents when you verify your business. Small differences, such as a
          missing “Private Limited” or an old address, can lead to a rejection.
        </p>
        <Callout tone="warning" title="Changing details after verification">
          <p>If your business is already verified, changing these details means verifying it again.</p>
        </Callout>
      </GuideSection>

      <GuideSection id="problems">
        <Problem title={<>There is no <Ui>Edit</Ui> button</>}>
          <p>You don’t have full control of the portfolio. Ask a person who has it to give it to you, or to make the change.</p>
        </Problem>
        <Problem title="The website isn’t accepted">
          <p>Check that it opens, starts with https and shows the same business name.</p>
        </Problem>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="choose-phone-number" />. When you want higher limits, see{' '}
          <GuideLink slug="meta-business-verification" />.
        </p>
      </GuideSection>
    </>
  )
}
