// The questions and answers of the "Fix common setup problems" guide. The guide shows this text, and
// seo.ts writes the same text as FAQ structured data, so the two can't differ. Plain text only.
// Sources: Meta research topics 1, 4, 5, 6 and 9 [O] (error codes and fixes), the coordinator's notes
// (3441070/3441072 = number active on WhatsApp; 133005 and "Setup didn't finish" for an old two-step
// PIN: turn it off in WhatsApp Manager, then retry) and the UpChatz dashboard's own messages.
import { numberRule, site } from '../../config/site'

export type SetupProblem = {
  question: string
  answer: string
  /** A guide with the full steps: its slug, and optionally a heading. */
  guide?: { slug: string; hash?: string }
}

export type SetupProblemGroup = {
  /** The guide heading this group sits under (registry `headings`). */
  id: string
  items: SetupProblem[]
}

export const setupProblemGroups: SetupProblemGroup[] = [
  {
    id: 'signing-up',
    items: [
      {
        question: 'Meta’s window doesn’t open when I press Continue with Facebook.',
        answer: `Your browser probably blocked the pop-up. Allow pop-ups for ${site.name} and press Continue with Facebook again. If ${site.name} says it couldn’t load Facebook’s signup window, an ad blocker or a browser setting is blocking connect.facebook.net: allow it, then reload the page.`,
        guide: { slug: 'connect-whatsapp-number', hash: 'open-connect' },
      },
      {
        question: 'The Facebook window closed and nothing was connected.',
        answer: `${site.name} says the Facebook window was closed before signup finished, or that Meta finished its part but the window was closed too early. Meta sends the connection only when you press the button on its last screen. Press Continue with Facebook again, choose the same business and number, and go through the window to the end.`,
        guide: { slug: 'connect-whatsapp-number', hash: 'meta-window' },
      },
      {
        question: `${site.name} says Meta couldn’t finish the signup.`,
        answer: `Meta showed an error in its own window. ${site.name} shows Meta’s message, an error code and a session ID. Fix what Meta says, then press Try again. If you need help, email ${site.email.support} with the error code and session ID.`,
        guide: { slug: 'connect-whatsapp-number', hash: 'problems' },
      },
      {
        question: 'Meta says my Facebook account is too new, or asks for two-factor authentication.',
        answer:
          'Use a Facebook account you already use, or wait a few hours and use the new one normally. If Meta asks for two-factor authentication, turn it on for your Facebook account, then try again.',
        guide: { slug: 'facebook-account', hash: 'two-factor' },
      },
      {
        question: 'Meta says I need full control of the business portfolio.',
        answer: 'Ask a person with full control of the portfolio to give it to you, or to connect the number for you.',
        guide: { slug: 'meta-business-portfolio', hash: 'already-have-one' },
      },
      {
        question: `I don’t see Connect WhatsApp in ${site.name}.`,
        answer: `Only the workspace owner and admins can connect a number. Ask the owner to connect it, or to make you an admin.`,
      },
    ],
  },
  {
    id: 'number-and-code',
    items: [
      {
        question: 'Meta says the number is already on WhatsApp (for example error 3441069, 3441070 or 3441072).',
        answer: `The number is still active on WhatsApp or the WhatsApp Business app. ${numberRule.ifActive} ${numberRule.historyLost}`,
        guide: { slug: 'number-already-on-whatsapp' },
      },
      {
        question: 'Setup didn’t finish because of a two-step verification PIN (error 133005).',
        answer: `The number still has a different six-digit PIN from an earlier setup, so Meta refuses ours. ${site.name} then asks for that PIN: enter the six-digit PIN set for this number and press Register with this PIN. If you don’t know it, turn the PIN off or change it. In WhatsApp Manager, open Account tools, then Phone numbers, choose the number and open Two-step verification. If there is no Two-step verification tab, there is no PIN to turn off. If the number is still on the WhatsApp or WhatsApp Business app, the setting is usually in the app under Settings, Account, Two-step verification. After turning it off, press Retry without a PIN.`,
      },
      {
        question: 'The verification code doesn’t arrive.',
        answer:
          'Check the number and the phone’s signal, or ask for a phone call instead of an SMS. A landline needs international calls allowed and no call forwarding or menu. If Meta says you asked for too many codes, wait the time it shows before you try again.',
        guide: { slug: 'choose-phone-number', hash: 'landline' },
      },
      {
        question: 'Meta says the number is connected to another provider, a Facebook Page or the Meta Business Suite inbox.',
        answer:
          'Disconnect the number there first: at the other provider, or by removing WhatsApp from that Page or inbox. Or use another number.',
        guide: { slug: 'number-already-on-whatsapp', hash: 'another-provider' },
      },
      {
        question: 'Meta says the number belongs to another business portfolio.',
        answer: 'Choose that portfolio in Meta’s window, or use another number.',
      },
      {
        question: 'Meta says the number is blocked on WhatsApp.',
        answer: 'WhatsApp has banned the number. Appeal the ban with WhatsApp, or use another number.',
      },
    ],
  },
  {
    id: 'name-and-payments',
    items: [
      {
        question: 'My display name was declined.',
        answer:
          'Under Meta’s current rules the name must clearly relate to your legal business name and your public branding, without promotional words or a common word alone. Change it in WhatsApp Manager and Meta reviews it again.',
        guide: { slug: 'whatsapp-display-name' },
      },
      {
        question: 'Meta won’t save my card.',
        answer:
          'Some businesses report that Meta wouldn’t save an Indian card. Meta takes Visa and Mastercard credit cards. Approve your bank’s one-time password, call your bank or try another card. UPI prepaid is the other option, but the choice between UPI and card can’t be changed later for the same account.',
        guide: { slug: 'meta-payment-method' },
      },
    ],
  },
  {
    id: 'sending',
    items: [
      {
        question: `${site.name} says Start your trial to send messages.`,
        answer: `Nothing can be sent until the trial or a plan is paid. The workspace owner presses Start trial at the top of the dashboard.`,
        guide: { slug: 'upchatz-trial-and-plans', hash: 'start-trial' },
      },
      {
        question: 'A message fails with a payment error (error 131042).',
        answer: 'Meta couldn’t charge your account. Check your payment method or UPI balance at Meta, and that the account is billed in rupees.',
        guide: { slug: 'meta-payment-method' },
      },
      {
        question: 'I can’t reply: the window is closed (error 131047).',
        answer:
          'More than 24 hours have passed since the customer’s last message. Send an approved template instead. You can reply normally again once the customer writes.',
        guide: { slug: 'first-message', hash: 'templates' },
      },
      {
        question: 'Meta held back a marketing message (error 131049).',
        answer: 'Meta limits how many marketing messages one person receives. Wait at least a day before you send to that person again.',
      },
    ],
  },
]

/** Every question and answer, in page order. */
export const setupProblems: SetupProblem[] = setupProblemGroups.flatMap((group) => group.items)
