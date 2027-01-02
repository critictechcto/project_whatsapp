// Guide: how many customers you can message in a day (Meta's messaging limit). Sources, checked
// 31 December 2026: Meta's messaging limits page
// (developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits: unique users
// outside a customer service window in a moving 24 hours, per business portfolio, 250 → 2,000 →
// 10,000 → 100,000 → unlimited, the scaling paths to 2,000 and automatic scaling), Meta's error code
// reference (131048, 131064, 131049 and the other pause codes; no code is documented for going over
// the limit), and UpChatz's own estimate and auto-pause (docs/contracts/messaging-limits.md).
import { failureHelpSlug } from '../../../components/app/whatsapp/failureCodes'
import { site } from '../../../config/site'
import { Callout } from '../components/Callout'
import { GuideLink, GuideSection, List, Ui } from '../components/prose'

export default function MessagingLimit() {
  return (
    <>
      <GuideSection id="what-it-is">
        <p>
          Under Meta’s current rules, your messaging limit is how many <strong className="font-semibold text-ink">different
          customers</strong> you can message outside an open chat in a <strong className="font-semibold text-ink">moving 24
          hours</strong>. An open chat means the customer wrote to you in the last 24 hours, so you are inside the 24-hour
          customer service window.
        </p>
        <List>
          <li>
            Replies inside the 24-hour window don’t use the limit. Only messages to customers who haven’t written to you in
            the last 24 hours count, and those must be approved templates.
          </li>
          <li>It counts people, not messages: three templates to the same customer count once.</li>
          <li>
            Meta sets the limit for your whole{' '}
            <GuideLink slug="words-explained" hash="meta-words">
              business portfolio
            </GuideLink>
            . Every number in the portfolio shares it, so one number can use it all.
          </li>
        </List>
      </GuideSection>

      <GuideSection id="levels">
        <p>Under Meta’s current rules, a new business portfolio starts at 250 customers in 24 hours. The next levels are:</p>
        <List>
          <li>2,000, after you complete one of Meta’s scaling paths (see below);</li>
          <li>10,000, then 100,000, then unlimited, which Meta may give automatically.</li>
        </List>
        <p>
          You can see your limit in WhatsApp Manager under <Ui>Account tools</Ui>, <Ui>Messaging limits</Ui>. {site.name}{' '}
          shows it too, as Meta reports it.
        </p>
      </GuideSection>

      <GuideSection id="see-whats-left">
        <p>
          On <Ui>Home</Ui> and on the <Ui>WhatsApp</Ui> page, {site.name} shows <em>Meta sending limit</em>, for example
          “About 180 of 250 customers left (last 24 hours)”, with a bar. When you review a campaign, it compares the
          audience with what is left and warns you if the campaign is bigger. The warning never stops you from launching.
        </p>
        <Callout tone="important" title="It is an estimate">
          <p>
            Meta doesn’t show how much of the limit is used, so {site.name} counts the template messages it sent to
            customers who hadn’t written to you in the 24 hours before. Messages sent from another app, tool or account in
            the same business portfolio aren’t counted, so the real figure may be higher.
          </p>
        </Callout>
        <p>
          When the limit is <em>nearly used</em> (80% or more), the display turns amber. When it is <em>used up</em>, Meta
          may not deliver to new customers outside an open chat until room comes back. Messages to customers with an open
          chat still go out.
        </p>
      </GuideSection>

      <GuideSection id="comes-back">
        <p>
          The limit doesn’t reset at midnight. Each customer you messaged takes up room for 24 hours from your last message
          to them, then the room comes back. So room comes back bit by bit through the day, and {site.name} shows when the next customer
          frees up.
        </p>
        <p>
          If a campaign is bigger than the room left, you can send it to a smaller audience now and the rest later, or
          schedule it for a time when more room is back.
        </p>
      </GuideSection>

      <GuideSection id="raise">
        <p>Under Meta’s current rules, a business portfolio can reach 2,000 in either of these ways:</p>
        <List>
          <li>
            Verify your business with Meta. See <GuideLink slug="meta-business-verification" />.
          </li>
          <li>
            Send 2,000 delivered template messages outside the 24-hour window, to different customers, within a moving 30 days,
            using templates with a high quality rating.
          </li>
        </List>
        <p>
          After that, Meta looks at the quality of your messages and approves or refuses the increase. Later, Meta may raise
          the limit further by itself, based in part on your messaging quality and on how much of your current limit you
          use. Meta doesn’t promise an increase or a date.
        </p>
        <p>
          To keep quality good: message only people who opted in, send fewer and more useful marketing messages, and stop
          messaging people who ask you to.
        </p>
      </GuideSection>

      <GuideSection id="when-meta-restricts">
        <p>
          {site.name} doesn’t hold messages back to stay under the limit. Meta documents no error code for going over it:
          Meta may simply not deliver some messages. The closest codes are these two:
        </p>
        <List>
          <li>
            <strong className="font-semibold text-ink">131048</strong>: Meta limited how many messages your number can send,
            often after many blocks or spam reports. See{' '}
            <GuideLink slug={failureHelpSlug('131048')} hash="code-131048">
              error 131048
            </GuideLink>
            .
          </li>
          <li>
            <strong className="font-semibold text-ink">131064</strong>: Meta limited your account because some templates were
            in the wrong category. See{' '}
            <GuideLink slug={failureHelpSlug('131064')} hash="code-131064">
              error 131064
            </GuideLink>
            .
          </li>
        </List>
        <p>
          {site.name} pauses a campaign by itself and says why when Meta reports one of these during it. The same happens for a
          restriction or payment problem on the account (131031, 368, 131042), a problem with the number’s registration
          (133010, 131045), a test number whose display name isn’t approved (131037), or maintenance on the account (131057).
          Customers not sent yet stay in the campaign, and customers whose message failed aren’t sent again. Other running campaigns on the same number, or the
          same account, pause too. Fix the cause, then press <Ui>Resume</Ui> on the campaign: {site.name} never resumes by
          itself. For a registration problem, {site.name} checks the number with Meta: if Meta confirms it, the number
          shows <Ui>Failed</Ui> on the WhatsApp page with <Ui>Retry registration</Ui> in its menu. If it still shows{' '}
          <Ui>Registered</Ui>, check it in WhatsApp Manager and contact us at {site.email.support}.
        </p>
      </GuideSection>

      <GuideSection id="per-person-limit">
        <p>
          Error <strong className="font-semibold text-ink">131049</strong> is a different limit. Meta may hold back a
          marketing message for one person, for example when they already got many marketing messages from businesses.
          Meta publishes no number for it, it is not your account’s messaging limit, and it doesn’t pause your campaign. See{' '}
          <GuideLink slug={failureHelpSlug('131049')} hash="code-131049">
            error 131049
          </GuideLink>
          .
        </p>
      </GuideSection>

      <GuideSection id="next">
        <p>
          See why other messages failed in <GuideLink slug="message-not-delivered" />, or learn the words in{' '}
          <GuideLink slug="words-explained" hash="whatsapp-words" />.
        </p>
      </GuideSection>
    </>
  )
}
