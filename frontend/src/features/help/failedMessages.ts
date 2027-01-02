// The sections of the guide "Why a WhatsApp message failed": its overview and code finder
// (articles/message-not-delivered.tsx) and one page per cause (FAILURE_PAGES, articles/failed-*.tsx).
// One section per anchor of the dashboard's shared code list (components/app/whatsapp/failureCodes.ts),
// which gives each section its title, codes and page. This file holds the longer text, so it stays in
// the guide's own chunks and out of the dashboard and the help centre's chunk. Plain text only.
// Sources (checked 31 December 2026): Meta's error code reference
// developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes/, the per-user marketing limit
// page (…/templates/marketing-templates/per-user-limits), the experiments page
// (…/whatsapp/support/experiments), the address messages page (…/messages/address-messages/) and the
// pricing page (…/whatsapp/pricing); the throughput page (…/business-messaging/whatsapp/throughput), checked
// 2 January 2027 for 130429. UpChatz's own codes: apps.inbox.sending and campaigns.tasks.
import { FAILURE_PAGES, failureCodes, type FailureCode } from '../../components/app/whatsapp/failureCodes'
import { helpHref, site } from '../../config/site'

export type FailureGroupId =
  | 'customer'
  | 'marketing-rules'
  | 'template'
  | 'your-account'
  | 'payment'
  | 'stopped-by-upchatz'
  | 'meta-problem'

/** Who can fix it. */
export type Fixer = 'you' | 'customer' | 'upchatz' | 'meta' | 'wait'

export type FailureSection = {
  /** The section's id, the same as `anchor` in failureCodes.ts. */
  anchor: string
  /** The guide heading (registry `headings`) it sits under. */
  group: FailureGroupId
  /** Short name in the "find your code" list, for UpChatz's own codes (they have no number). */
  chip?: string
  means: string
  why?: string
  todo: string
  resend: { answer: 'yes' | 'wait' | 'no'; text: string }
  who: Fixer[]
  /** A guide with the full steps. */
  guide?: { slug: string; hash?: string }
}

export const fixerLabels: Record<Fixer, string> = {
  you: 'You',
  customer: 'Your customer',
  upchatz: 'UpChatz',
  meta: 'Meta',
  wait: 'Nobody: wait',
}
export const resendLabels = { yes: 'Yes', wait: 'Wait', no: 'No' } as const

export const failureSections: FailureSection[] = [
  // The customer's number or phone.
  {
    anchor: 'code-131026',
    group: 'customer',
    means: 'WhatsApp couldn’t deliver the message to this number.',
    why: 'Under Meta’s current rules, the number may not be on WhatsApp, the customer may not have accepted WhatsApp’s latest terms, or their WhatsApp app may be very old.',
    todo: 'Check that the number is right, with the country code. Then ask the customer, by a call or SMS, to send you a WhatsApp message, accept any new terms WhatsApp shows them and update the app.',
    resend: { answer: 'no', text: 'Not until the customer can get messages. Sending again now gives the same error.' },
    who: ['customer'],
  },
  {
    anchor: 'code-1026',
    group: 'customer',
    means: 'The customer’s WhatsApp can’t show this kind of message, so WhatsApp dropped it.',
    why: 'Some messages, such as the address form for orders in India, need a WhatsApp app that supports them.',
    todo: 'Send a plain text message instead. For store orders, UpChatz asks buyers whose WhatsApp can’t show the form to type their address.',
    resend: { answer: 'no', text: 'Not the same kind of message. A plain text message works.' },
    who: ['you', 'customer'],
  },
  {
    anchor: 'code-131050',
    group: 'customer',
    means: 'The customer turned off marketing messages from your business in WhatsApp.',
    why: 'WhatsApp lets people stop marketing messages from any business.',
    todo: 'Don’t send them marketing messages. When they message you, you can still reply.',
    resend: { answer: 'no', text: 'Meta says they won’t get it.' },
    who: ['customer'],
  },
  {
    anchor: 'code-131056',
    group: 'customer',
    means: 'Your number sent this customer many messages in a short time.',
    why: 'Meta limits how fast one number can message the same person.',
    todo: 'Wait a little before you message this customer again. You can keep messaging other customers.',
    resend: { answer: 'wait', text: 'Yes, after a short wait.' },
    who: ['you'],
  },
  {
    anchor: 'code-131021',
    group: 'customer',
    means: 'The message was sent to the same number it was sent from.',
    why: 'This usually happens when you test with your business number as the customer.',
    todo: 'Test from another phone, such as your personal number.',
    resend: { answer: 'no', text: 'Not to your own business number.' },
    who: ['you'],
    guide: { slug: 'first-message', hash: 'test-message' },
  },

  // Meta's marketing rules.
  {
    anchor: 'code-131049',
    group: 'marketing-rules',
    means: 'Meta didn’t deliver this marketing message, to keep engagement on WhatsApp healthy.',
    why: 'Under Meta’s current rules, Meta may limit how many marketing messages a person gets from all businesses together, more so when they read few of them. Meta doesn’t publish the number. Sending to the same person again and again can keep them blocked for up to 24 hours.',
    todo: 'Wait at least 24 hours before you try this customer again. Marketing messages sent in the 24 hours after the customer replies to one of your marketing messages don’t count toward the limit. Send fewer, more useful marketing messages. This limit is per person and is not your account’s messaging limit, so a campaign keeps sending to everyone else.',
    resend: { answer: 'wait', text: 'Wait at least 24 hours. Even then, Meta doesn’t promise delivery.' },
    who: ['wait'],
    guide: { slug: 'messaging-limit', hash: 'per-person-limit' },
  },
  {
    anchor: 'code-130472',
    group: 'marketing-rules',
    means: 'The customer is part of a test Meta runs: a very small share of WhatsApp users get no marketing templates from any business.',
    why: 'Meta runs these tests with no end date, and nobody can opt out. The message goes through only while the customer has an open chat with you, for example after they wrote to you. Meta says it doesn’t charge for these messages.',
    todo: 'Contact the customer another way, such as a call or SMS, and ask them to message you on WhatsApp. While that chat is open, send the message again.',
    resend: { answer: 'no', text: 'Sending again gives the same error, unless the customer has messaged you first.' },
    who: ['customer'],
  },
  {
    anchor: 'code-131066',
    group: 'marketing-rules',
    means: 'A coming change: from March 2027, Meta plans to show this code when it doesn’t deliver a marketing message because of the template’s quality. Until then, these cases show code 131049.',
    why: 'Meta judges templates by how people react to them.',
    todo: 'Improve the template: make it useful, clear and personal, and send it only to people who want it. Meta says changes don’t guarantee delivery.',
    resend: { answer: 'no', text: 'Not as it is. Improve the template first.' },
    who: ['you'],
  },
  {
    anchor: 'code-131064',
    group: 'marketing-rules',
    means: 'Meta limited how many messages your account can send because some templates were in the wrong category.',
    why: 'Meta checks that each template’s category, such as Marketing or Utility, matches what the message says.',
    todo: 'When you create a template, pick the category that fits it: offers, sales and promotions are Marketing. Meta lifts the limit by itself after its enforcement period. UpChatz pauses your running campaigns on this account when Meta reports this code, so the customers not sent yet aren’t missed. Resume them once the limit is lifted.',
    resend: { answer: 'wait', text: 'After Meta lifts the limit.' },
    who: ['you'],
    guide: { slug: 'messaging-limit', hash: 'when-meta-restricts' },
  },

  // The 24-hour window, the template or the message.
  {
    anchor: 'code-131047',
    group: 'template',
    means: 'More than 24 hours have passed since the customer last messaged you. When UpChatz sees this before sending, it shows Not sent instead.',
    why: 'WhatsApp lets you send any message for 24 hours after the customer writes. After that, only templates Meta has approved.',
    todo: 'Send an approved template instead: press Send template in the conversation.',
    resend: { answer: 'no', text: 'Not as a normal message. Send a template.' },
    who: ['you'],
    guide: { slug: 'first-message', hash: 'service-window' },
  },
  {
    anchor: 'code-132000',
    group: 'template',
    means: 'The message had more or fewer values than the template has variables, such as {{1}}.',
    todo: 'Check that every variable of the template has a value or a fallback, then send again.',
    resend: { answer: 'no', text: 'Not as it is. Fix the values first.' },
    who: ['you'],
  },
  {
    anchor: 'code-132001',
    group: 'template',
    means: 'Meta has no approved template with this name in this language.',
    why: 'The template may still be in review, or it was rejected, deleted or made in another language.',
    todo: 'Open Templates in UpChatz and check that it shows Approved. Then send again.',
    resend: { answer: 'no', text: 'Not until Meta approves the template.' },
    who: ['you'],
  },
  {
    anchor: 'code-132005',
    group: 'template',
    means: 'A translation of the template is longer than Meta allows.',
    todo: 'Shorten the text of that language, and send again once Meta approves the template.',
    resend: { answer: 'no', text: 'Not until the text is shorter.' },
    who: ['you'],
  },
  {
    anchor: 'code-132007',
    group: 'template',
    means: 'Meta found that the template’s content goes against a WhatsApp policy.',
    todo: 'Read Meta’s reason in WhatsApp Manager, change the content and create the template again.',
    resend: { answer: 'no', text: 'Not with this template.' },
    who: ['you'],
  },
  {
    anchor: 'code-132012',
    group: 'template',
    means: 'A value for one of the template’s variables wasn’t in the format the template expects.',
    todo: 'Check the values and fallbacks used for the template, then send again.',
    resend: { answer: 'no', text: 'Not as it is. Fix the values first.' },
    who: ['you'],
  },
  {
    anchor: 'code-132015',
    group: 'template',
    means: 'Meta paused the template because of its low quality.',
    why: 'Meta rates templates by how customers react to them, for example when many block or report them.',
    todo: 'Edit the template to make it more useful, and send it again once Meta approves it.',
    resend: { answer: 'no', text: 'Not until Meta approves it again.' },
    who: ['you'],
  },
  {
    anchor: 'code-132016',
    group: 'template',
    means: 'Meta paused the template too many times for low quality and turned it off for good.',
    todo: 'Create a new template with different content.',
    resend: { answer: 'no', text: 'Not with this template.' },
    who: ['you'],
  },
  {
    anchor: 'code-131009',
    group: 'template',
    means: 'Something in the message was missing or not accepted by Meta, such as a link, a button or a variable.',
    todo: 'Check the message and the template’s values, then send again. If it keeps happening, contact us with the code.',
    resend: { answer: 'no', text: 'Not as it is. Fix the message first.' },
    who: ['you', 'upchatz'],
  },
  {
    anchor: 'code-131051',
    group: 'template',
    means: 'Meta doesn’t accept this kind of message.',
    todo: 'Send it as text, a picture or a document instead. If it keeps happening, contact us.',
    resend: { answer: 'no', text: 'Not the same kind of message.' },
    who: ['you', 'upchatz'],
  },
  {
    anchor: 'code-131053',
    group: 'template',
    means: 'Meta couldn’t upload the file in the message, for example because WhatsApp doesn’t accept that file type.',
    todo: 'Send a common file type instead, such as a JPG or PNG picture or a PDF document.',
    resend: { answer: 'no', text: 'Not the same file.' },
    who: ['you'],
  },

  // Your number or account.
  {
    anchor: 'code-131048',
    group: 'your-account',
    means: 'Meta limited how many messages your number can send.',
    why: 'This may happen when customers blocked or reported too many of your earlier messages as spam.',
    todo: 'Check your number’s quality rating in WhatsApp Manager. Send only to people who opted in, and send fewer marketing messages for a while. UpChatz pauses your running campaigns on this number when Meta reports this code, so the customers not sent yet aren’t missed. Resume them once Meta lifts the limit.',
    resend: { answer: 'wait', text: 'Later, once Meta lifts the limit.' },
    who: ['you'],
    guide: { slug: 'messaging-limit', hash: 'when-meta-restricts' },
  },
  {
    anchor: 'code-131031',
    group: 'your-account',
    means: 'Meta restricted or locked your Messaging account (on some screens: WhatsApp Business Account).',
    why: 'For example, Meta found that the account broke a WhatsApp policy, or details in the request didn’t match the account, such as a wrong two-step PIN.',
    todo: 'Open WhatsApp Manager to see Meta’s reason. If you think it’s a mistake, Meta may let you ask for a review there. If the reason is a wrong two-step PIN, set the PIN again on the WhatsApp page in UpChatz. UpChatz pauses your running campaigns on this account when Meta reports this code; resume them once it’s fixed.',
    resend: { answer: 'no', text: 'Not until Meta lifts the restriction.' },
    who: ['you', 'meta'],
    guide: { slug: 'setup-problems', hash: 'number-and-code' },
  },
  {
    anchor: 'code-130497',
    group: 'your-account',
    means: 'Meta doesn’t let your account message people in this customer’s country.',
    why: 'Under Meta’s current rules some countries, such as Brazil and Indonesia, have limits for businesses from other countries or in some kinds of business.',
    todo: 'Check the customer’s country. If you think the limit is wrong, contact Meta support.',
    resend: { answer: 'no', text: 'Not to this country.' },
    who: ['meta'],
  },
  {
    anchor: 'code-133010',
    group: 'your-account',
    means: 'Meta says your number isn’t registered to send messages on the WhatsApp Business Platform. When UpChatz already knows the number isn’t ready before sending, it shows Not sent instead.',
    why: 'For example, connecting didn’t finish, or the number was removed, deleted or registered somewhere else at Meta.',
    todo: `Open the WhatsApp page in UpChatz. If the number shows Failed, open the menu next to it and choose Retry registration; Meta may ask for the number’s two-step PIN. If it shows Pending, finish connecting it there. UpChatz checks with Meta before it shows Failed, so if the number still shows Registered, check it in WhatsApp Manager and contact us at ${site.email.support}; we’ll help you get it sending again. For 133010 and 131045, UpChatz pauses your running campaigns on this number, so the customers not sent yet aren’t missed. Resume them once the number can send again.`,
    resend: { answer: 'no', text: 'Not until the number is registered again.' },
    who: ['you'],
    guide: { slug: 'connect-whatsapp-number' },
  },
  {
    anchor: 'code-131037',
    group: 'your-account',
    means: 'Your number is one of Meta’s 555 test numbers, and its display name isn’t approved yet.',
    why: 'Under Meta’s current rules a 555 test number needs an approved display name before it can send. Real business numbers don’t normally get this code.',
    todo: 'Change the number’s display name in WhatsApp Manager and wait for Meta to approve it. UpChatz pauses your running campaigns on this number when Meta reports this code; resume them once the name is approved.',
    resend: { answer: 'wait', text: 'After Meta approves the display name.' },
    who: ['you', 'meta'],
  },
  {
    anchor: 'code-190',
    group: 'your-account',
    means: 'Meta no longer accepts UpChatz’s connection to your WhatsApp account.',
    why: 'The access expired or was removed, for example in your Meta business settings.',
    todo: 'Open the WhatsApp page in UpChatz and connect again. If it keeps happening, contact us.',
    resend: { answer: 'no', text: 'Not until you connect again.' },
    who: ['you'],
    guide: { slug: 'connect-whatsapp-number' },
  },

  // Payment.
  {
    anchor: 'code-131042',
    group: 'payment',
    means: 'Meta couldn’t charge your Messaging account (on some screens: WhatsApp Business Account) for the message.',
    why: 'For example, no payment method is added, a card failed, there isn’t enough money in your UPI prepaid balance, or Meta suspended the account.',
    todo: 'Open Meta’s billing settings and add or fix the payment method. If you pay by UPI, check Available funds and add funds. Then send again. UpChatz pauses your running campaigns on this account when Meta reports this code; resume them once the payment works.',
    resend: { answer: 'wait', text: 'After the payment method works or the funds arrive.' },
    who: ['you'],
    guide: { slug: 'meta-payment-method' },
  },

  // Stopped by UpChatz before WhatsApp.
  {
    anchor: 'plan-ended',
    group: 'stopped-by-upchatz',
    chip: 'Plan ended',
    means: 'UpChatz didn’t send the message because your plan had ended.',
    todo: 'Choose a plan on the Billing page, then send again.',
    resend: { answer: 'yes', text: 'Yes, after you choose a plan.' },
    who: ['you'],
    guide: { slug: 'upchatz-trial-and-plans', hash: 'choose-plan' },
  },
  {
    anchor: 'template-now-marketing',
    group: 'stopped-by-upchatz',
    chip: 'Now marketing',
    means: 'Meta changed the template’s category to marketing after your website asked UpChatz to send it, so UpChatz didn’t send it.',
    why: 'Under Meta’s current rules, Meta decides a template’s category and can change it, sometimes at once. The UpChatz API sends marketing templates only on plans with campaigns, and only to people who agreed to offers (marketing_permission).',
    todo: 'Send a template Meta treats as utility, or, on a plan with campaigns, send it again with a new reference and marketing_permission: true for people who ticked the offers box.',
    resend: { answer: 'yes', text: 'Yes, once the plan and the permission allow it.' },
    who: ['you'],
    guide: { slug: 'api-templates-and-permission', hash: 'template-categories' },
  },
  {
    anchor: 'plan-lost-campaigns',
    group: 'stopped-by-upchatz',
    chip: 'Plan without campaigns',
    means: 'Your website asked UpChatz to send a marketing template, and by the time it was due your plan no longer included campaigns, so UpChatz didn’t send it.',
    todo: 'Change to a plan with campaigns on the Billing page, or send a utility template, with a new reference.',
    resend: { answer: 'yes', text: 'Yes, once your plan includes campaigns.' },
    who: ['you'],
    guide: { slug: 'api-templates-and-permission', hash: 'template-categories' },
  },
  {
    anchor: 'api-template-not-supported',
    group: 'stopped-by-upchatz',
    chip: 'Template not supported',
    means: 'Meta moved the template to a category the UpChatz API can’t send, such as authentication, after your website asked UpChatz to send it, so UpChatz didn’t send it.',
    todo: 'Send another approved template with a new reference.',
    resend: { answer: 'no', text: 'Not with this template.' },
    who: ['you'],
    guide: { slug: 'api-templates-and-permission', hash: 'template-categories' },
  },
  {
    anchor: 'api-key-cancelled',
    group: 'stopped-by-upchatz',
    chip: 'Key cancelled',
    means: 'The API key was cancelled after your website asked UpChatz to send the message and before it went out, so UpChatz didn’t send it.',
    todo: 'If you cancelled the key on purpose, nothing to do. Otherwise put an active key on your website and send again with a new reference.',
    resend: { answer: 'yes', text: 'Yes, with an active key.' },
    who: ['you'],
    guide: { slug: 'api-key-security', hash: 'key-leaked' },
  },
  {
    anchor: 'trial-required',
    group: 'stopped-by-upchatz',
    chip: 'Trial not paid',
    means: 'UpChatz didn’t send the message because the trial or a plan isn’t paid yet.',
    todo: 'Start your trial or choose a plan on the Billing page, then send again.',
    resend: { answer: 'yes', text: 'Yes, once the trial or a plan is paid.' },
    who: ['you'],
    guide: { slug: 'upchatz-trial-and-plans', hash: 'start-trial' },
  },
  {
    anchor: 'not-connected',
    group: 'stopped-by-upchatz',
    chip: 'No number connected',
    means: 'No WhatsApp number was connected when the message was due.',
    todo: 'Connect your number on the WhatsApp page, then send again.',
    resend: { answer: 'yes', text: 'Yes, after you connect a number.' },
    who: ['you'],
    guide: { slug: 'connect-whatsapp-number' },
  },
  {
    anchor: 'opted-out',
    group: 'stopped-by-upchatz',
    chip: 'Opted out',
    means: 'The customer opted out of your messages, so UpChatz didn’t send it.',
    why: 'For example, they replied STOP, or someone in your team marked them as opted out.',
    todo: 'Respect their choice. When they message you again, you can reply.',
    resend: { answer: 'no', text: 'No, unless they message you again.' },
    who: ['customer'],
  },
  {
    anchor: 'no-opt-in',
    group: 'stopped-by-upchatz',
    chip: 'No opt-in',
    means: 'Marketing templates need the customer’s recorded agreement, and this contact has none.',
    todo: 'Ask the customer if they want your offers on WhatsApp. When they agree, record the opt-in on the contact.',
    resend: { answer: 'no', text: 'Not until an opt-in is recorded.' },
    who: ['you'],
  },
  {
    anchor: 'template-not-approved',
    group: 'stopped-by-upchatz',
    chip: 'Template not approved',
    means: 'The template wasn’t approved by Meta when the message was due.',
    why: 'It may still be in review, or Meta rejected or paused it.',
    todo: 'Check its status in Templates, and send it once it shows Approved.',
    resend: { answer: 'wait', text: 'After Meta approves it.' },
    who: ['you'],
  },
  {
    anchor: 'file-missing',
    group: 'stopped-by-upchatz',
    chip: 'File missing',
    means: 'The file for this message was deleted, or UpChatz couldn’t read it.',
    todo: 'Upload the file again, then send again.',
    resend: { answer: 'yes', text: 'Yes, with the file uploaded again.' },
    who: ['you'],
  },
  {
    anchor: 'values-dont-fit',
    group: 'stopped-by-upchatz',
    chip: 'Values don’t fit',
    means: 'A value for this contact’s message didn’t fit the template.',
    todo: 'Check this contact’s details and the fallback values of the campaign, then send again.',
    resend: { answer: 'no', text: 'Not as it is. Fix the values first.' },
    who: ['you'],
  },
  {
    anchor: 'offer-code',
    group: 'stopped-by-upchatz',
    chip: 'Offer code',
    means: 'This contact’s offer code can’t be sent: it is empty, longer than 20 characters or has spaces.',
    todo: 'Fix the code on the contact, or the fallback code in the campaign.',
    resend: { answer: 'no', text: 'Not until the code is fixed.' },
    who: ['you'],
  },
  {
    anchor: 'not-confirmed',
    group: 'stopped-by-upchatz',
    chip: 'Not confirmed',
    means: 'UpChatz can’t tell whether the message reached Meta.',
    why: 'The connection to Meta broke while sending, or Meta’s answer was incomplete. UpChatz doesn’t send it again by itself, so the customer never gets it twice.',
    todo: 'Ask the customer if they got it. If not, send it again.',
    resend: { answer: 'yes', text: 'Yes, if the customer didn’t get it.' },
    who: ['you'],
  },

  // A temporary problem at Meta.
  {
    anchor: 'code-131000',
    group: 'meta-problem',
    means: 'Meta couldn’t send the message because of a problem on its side.',
    why: 'Meta’s service was down or busy for a moment.',
    todo: 'Try again in a little while. If it keeps happening, contact us with the code.',
    resend: { answer: 'yes', text: 'Yes, in a little while.' },
    who: ['wait'],
  },
  {
    anchor: 'code-130429',
    group: 'meta-problem',
    means: 'Meta said your number reached its message speed limit (throughput): the number of messages it can handle each second.',
    why: 'Under Meta’s current rules, a number can handle up to 80 messages a second, or 20 if it is also used in the WhatsApp Business app, and messages customers send you count too. It can also happen when another app or tool sends from the same number at the same time. UpChatz tries each message again a few times, over about two and a half minutes, before it marks it as failed.',
    todo: 'Wait a while and check that no other app is sending from this number. Send one test message, for example from the inbox. If it goes through, send again only to the contacts who didn’t get it: on the campaign page, choose Failed in the recipients list to see who they are, then create a new campaign and add them under Individual contacts.',
    resend: { answer: 'wait', text: 'Yes, after a wait, and only to the contacts whose message failed.' },
    who: ['you', 'wait'],
  },
  {
    anchor: 'code-80007',
    group: 'meta-problem',
    means: 'Meta limited how many requests your WhatsApp Business Account (code 80007) or UpChatz’s app (code 4) can make to its API.',
    why: 'Meta counts requests to its API, not only messages, and stops them for a while when there are too many. Codes 17, 32 and 613 are Meta’s general request limits.',
    todo: 'Wait a while, then send again. If it keeps happening, contact us with the code and the time it happened.',
    resend: { answer: 'wait', text: 'Yes, after a wait.' },
    who: ['wait'],
  },
  {
    anchor: 'code-131057',
    group: 'meta-problem',
    means: 'Meta is working on your Messaging account (on some screens: WhatsApp Business Account).',
    why: 'For example, Meta may be raising how fast your number can send.',
    todo: 'Wait, then try again later. UpChatz pauses your running campaigns on this account when Meta reports this code, so the customers not sent yet aren’t missed. Resume them after a while. If Meta is still working on it, they pause again.',
    resend: { answer: 'wait', text: 'Later, when the work is done.' },
    who: ['wait'],
  },
]

/** The shared list's entries explained by a section: the first gives its title. */
export function entriesFor(anchor: string): FailureCode[] {
  return failureCodes.filter((entry) => entry.anchor === anchor)
}

/** Meta's numbered codes of a section, in list order. */
export function metaCodesOf(anchor: string): string[] {
  return entriesFor(anchor)
    .filter((entry) => (entry.outcome ?? 'not_delivered') === 'not_delivered')
    .flatMap((entry) => entry.codes)
}

/** The sections under a guide heading. */
export function sectionsIn(group: FailureGroupId): FailureSection[] {
  return failureSections.filter((section) => section.group === group)
}

/** The page a section is on: the page of its cause (failureCodes.ts `page`). */
export function pageOf(section: FailureSection): string {
  const [entry] = entriesFor(section.anchor)
  return FAILURE_PAGES[entry?.page ?? 'overview']
}

/** A link to a section on its page, or to one of Meta's codes in it (`#code-368`). */
export function sectionHref(section: FailureSection, code?: string): string {
  return helpHref(pageOf(section), code ? `code-${code}` : section.anchor)
}
