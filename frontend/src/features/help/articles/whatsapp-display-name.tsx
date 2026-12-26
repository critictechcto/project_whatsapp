// Guide: display names. Source: Meta research topic 5 [O] (rules, "[Brand] by [company]", what's not
// allowed, review when the limit rises, the edit path in WhatsApp Manager, 10 changes in 30 days);
// review time is [NC], so no time is promised. UpChatz's badges come from whatsapp/meta.ts
// ("Name in review", "Name declined", "Name expired").
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, TextLink, Ui } from '../components/prose'
import { Step, Steps } from '../components/Steps'

export default function WhatsappDisplayName() {
  return (
    <>
      <GuideSection id="rules">
        <p>The display name is the business name customers see in WhatsApp. Under Meta’s current rules it must:</p>
        <List>
          <li>clearly relate to your business’s legal name;</li>
          <li>match your public branding, such as your website, shop sign or social media pages.</li>
        </List>
        <p>If your brand differs from the company name, write it as “Brand by Company”. Meta doesn’t allow:</p>
        <List>
          <li>a common word alone, such as “Fashion” or “Sweets”;</li>
          <li>a place alone, such as “Chennai”;</li>
          <li>words like “Official” or “Verified”;</li>
          <li>Meta’s brand names, such as WhatsApp;</li>
          <li>promotional text, web addresses or email addresses.</li>
        </List>
      </GuideSection>

      <GuideSection id="examples">
        <List>
          <li>
            <strong className="font-semibold text-ink">Sharma Sweets</strong> for Sharma Sweets Private Limited: accepted
            when the website and shop use the same name.
          </li>
          <li>
            <strong className="font-semibold text-ink">Kanchi Silks by Sharma Textiles</strong>: a brand with a different
            company name.
          </li>
          <li>
            <strong className="font-semibold text-ink">Best Sweets Big Sale</strong>: refused, it is promotional.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="check-status">
        <p>
          Under Meta’s current rules, the review starts by itself, for example when your number’s messaging limit rises.
          Until the name is approved, customers may see your phone number instead of the name. Meta gives no fixed time for the review.
        </p>
        <p>
          In {site.name}, open <Ui>Workspace</Ui>, then <Ui>WhatsApp</Ui>. Next to your number you may see{' '}
          <Ui>Name in review</Ui>, <Ui>Name declined</Ui> or <Ui>Name expired</Ui>. No label means there is nothing to fix. The label updates after {site.name} next checks your number.
        </p>
      </GuideSection>

      <GuideSection id="change-name">
        <p>You change the display name at Meta, in WhatsApp Manager.</p>
        <Steps label="Change the display name">
          <Step title="Open your phone numbers" see="your number in the list.">
            <p>
              Open{' '}
              <TextLink href="https://business.facebook.com/wa/manage/home/" external>
                WhatsApp Manager
              </TextLink>
              , then <Ui>Account tools</Ui>, then <Ui>Phone numbers</Ui>.
            </p>
          </Step>
          <Step title="Open the number’s profile" see={<>the <Ui>Display name</Ui> with an <Ui>Edit</Ui> button.</>}>
            <p>
              Choose your number, then <Ui>Profile</Ui>.
            </p>
          </Step>
          <Step
            title={
              <>
                Press <Ui>Edit</Ui> and send the new name
              </>
            }
            see={<>the new name in review, and <Ui>Name in review</Ui> in {site.name}.</>}
          >
            <p>Follow the rules above, then follow Meta’s screens to submit it.</p>
          </Step>
        </Steps>
        <Callout tone="important" title="Up to 10 changes in 30 days">
          <p>Under Meta’s current rules you can change the name at most 10 times in 30 days. Get it right first.</p>
        </Callout>
      </GuideSection>

      <GuideSection id="next">
        <p>
          Next: <GuideLink slug="meta-payment-method" />.
        </p>
      </GuideSection>
    </>
  )
}
