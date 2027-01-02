/**
 * The one list of failure codes the dashboard explains: Meta's Cloud API error codes on failed
 * messages and campaign recipients, and UpChatz's own codes for messages it stopped before WhatsApp.
 * The inbox, campaign recipients, analytics and the order timeline read it, and each entry links to
 * its section of the failed-message guide: on the page of its cause (`page`, one of `FAILURE_PAGES`,
 * e.g. /help/failed-customer-number/#code-131026), or on the overview /help/message-not-delivered/
 * for codes it doesn't explain (features/help/failedMessages.ts holds the pages' longer text; a test
 * checks every anchor here has a section on its page).
 *
 * Keep it small: it is part of the dashboard bundle (never import it from the landing page), and the
 * long help text stays in the help centre's own chunk. Meanings follow Meta's error code reference
 * (developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes/), checked 31 December 2026;
 * 130429 and the request limits again on 2 January 2027, with Meta's throughput page
 * (developers.facebook.com/documentation/business-messaging/whatsapp/throughput).
 */

/** How the dashboard words the failure. */
export type FailureOutcome =
  /** Meta (or WhatsApp) didn't deliver it: "Not delivered: …", with Meta's code. */
  | 'not_delivered'
  /** UpChatz stopped it before WhatsApp: "Not sent: …", no code. */
  | 'not_sent'
  /** UpChatz can't tell whether it went out: the reason alone, no code. */
  | 'unconfirmed'

export type FailureCode = {
  /** The codes stored on a message or recipient (`error_code`) that this entry explains. */
  codes: readonly string[]
  /** Section of the help guide: `code-<Meta code>`, or a word for UpChatz's own codes. */
  anchor: string
  /** The help page with that section: the page of its cause (`FAILURE_PAGES`). */
  page: FailurePage
  /** A short reason that reads after "Not delivered:" or "Not sent:", starting lower case. */
  reason: string
  /** One plain sentence: what it means or what to do. */
  explanation: string
  /** Default `not_delivered`. Anything else is an UpChatz code, shown without the code. */
  outcome?: FailureOutcome
}

/** The help guide about failed messages (its overview with the code finder), and its section for codes not listed. */
export const FAILURE_GUIDE_SLUG = 'message-not-delivered'
export const OTHER_CODE_ANCHOR = 'other-code'

/** The failed-message guide's pages: the overview, then one page per cause. */
export const FAILURE_PAGES = {
  overview: FAILURE_GUIDE_SLUG,
  customer: 'failed-customer-number',
  'marketing-rules': 'failed-marketing-rules',
  template: 'failed-template-or-message',
  account: 'failed-account-or-payment',
  'stopped-by-upchatz': 'failed-stopped-by-upchatz',
  'meta-problem': 'failed-meta-problem',
} as const

export type FailurePage = keyof typeof FAILURE_PAGES

export const failureCodes: readonly FailureCode[] = [
  // The customer's number or phone.
  {
    codes: ['131026'],
    anchor: 'code-131026',
    page: 'customer',
    reason: "the number isn't on WhatsApp or can't get messages",
    explanation:
      "The number may not be on WhatsApp, the customer may not have accepted WhatsApp's latest terms, or their WhatsApp may be too old.",
  },
  {
    codes: ['1026'],
    anchor: 'code-1026',
    page: 'customer',
    reason: "the customer's WhatsApp can't show this kind of message",
    explanation: "Their WhatsApp couldn't show this message, such as the address form. Send a plain text message instead.",
  },
  {
    codes: ['131050'],
    anchor: 'code-131050',
    page: 'customer',
    reason: 'the customer stopped marketing messages from you',
    explanation: "They chose in WhatsApp to stop marketing messages from your business. Don't send them more.",
  },
  {
    codes: ['131056'],
    anchor: 'code-131056',
    page: 'customer',
    reason: 'too many messages were sent to this customer in a short time',
    explanation: 'Wait a little, then try again. Other customers are not affected.',
  },
  {
    codes: ['131021'],
    anchor: 'code-131021',
    page: 'customer',
    reason: 'it was sent to your own business number',
    explanation: "WhatsApp can't send a message from a number to the same number.",
  },
  // Meta's marketing rules.
  {
    codes: ['131049'],
    anchor: 'code-131049',
    page: 'marketing-rules',
    reason: 'Meta held this message back for this customer',
    explanation:
      "Meta didn't deliver it to keep engagement healthy, for example because of its per-user marketing limit. Wait at least 24 hours before you try again.",
  },
  {
    codes: ['130472'],
    anchor: 'code-130472',
    page: 'marketing-rules',
    reason: 'the customer is part of a Meta experiment',
    explanation:
      "Meta doesn't send marketing templates to a very small share of people unless they have an open chat with you. Sending again gives the same error.",
  },
  {
    codes: ['131066'],
    anchor: 'code-131066',
    page: 'marketing-rules',
    reason: "Meta didn't deliver it because of the template's quality",
    explanation: 'Meta plans to use this code from March 2027. Improve the template before you send it again.',
  },
  {
    codes: ['131064'],
    anchor: 'code-131064',
    page: 'marketing-rules',
    reason: 'Meta limited your account because of template categories',
    explanation: 'Meta found templates in the wrong category and may lift the limit after a while. Running campaigns pause until you resume them.',
  },
  // The 24-hour window, the template or the message.
  {
    codes: ['131047', '470'],
    anchor: 'code-131047',
    page: 'template',
    reason: 'the 24-hour customer service window had closed',
    explanation: 'Outside the window WhatsApp only allows approved template messages.',
  },
  {
    codes: ['132000'],
    anchor: 'code-132000',
    page: 'template',
    reason: "the number of values didn't match the template",
    explanation: 'The message had more or fewer values than the template has variables.',
  },
  {
    codes: ['132001'],
    anchor: 'code-132001',
    page: 'template',
    reason: 'the template is not approved in this language',
    explanation: 'Meta found no approved template with this name and language.',
  },
  {
    codes: ['132005'],
    anchor: 'code-132005',
    page: 'template',
    reason: 'the translated text is too long',
    explanation: 'A translation of this template is longer than Meta allows.',
  },
  {
    codes: ['132007'],
    anchor: 'code-132007',
    page: 'template',
    reason: 'the template breaks a WhatsApp policy',
    explanation: "Meta found that the template's content goes against a WhatsApp policy.",
  },
  {
    codes: ['132012'],
    anchor: 'code-132012',
    page: 'template',
    reason: 'a value was in the wrong format',
    explanation: "A value for the template's variables didn't use the format the template expects.",
  },
  {
    codes: ['132015'],
    anchor: 'code-132015',
    page: 'template',
    reason: 'the template is paused for low quality',
    explanation: 'Edit the template, and send it again once Meta approves it.',
  },
  {
    codes: ['132016'],
    anchor: 'code-132016',
    page: 'template',
    reason: 'the template is turned off for good',
    explanation: 'Meta paused it too many times for low quality. Create a new template.',
  },
  {
    codes: ['131009', '131008', '100', '135000'],
    anchor: 'code-131009',
    page: 'template',
    reason: "Meta didn't accept something in the message",
    explanation: 'A value in the message was missing or not accepted by Meta.',
  },
  {
    codes: ['131051'],
    anchor: 'code-131051',
    page: 'template',
    reason: "WhatsApp doesn't support this kind of message",
    explanation: "Meta doesn't accept this message type.",
  },
  {
    codes: ['131053'],
    anchor: 'code-131053',
    page: 'template',
    reason: "the file couldn't be sent",
    explanation: "Meta couldn't upload the file, for example because WhatsApp doesn't accept that file type.",
  },
  // Your number or account.
  {
    codes: ['131048'],
    anchor: 'code-131048',
    page: 'account',
    reason: 'Meta limited sending from this number',
    explanation: 'Meta may restrict sending after many blocks or spam reports. Running campaigns on this number pause until you resume them.',
  },
  {
    codes: ['131031', '368'],
    anchor: 'code-131031',
    page: 'account',
    reason: 'Meta has restricted or locked this WhatsApp Business Account',
    explanation: 'Check the account status in WhatsApp Manager. Running campaigns on this account pause until you resume them.',
  },
  {
    codes: ['130497'],
    anchor: 'code-130497',
    page: 'account',
    reason: "your account can't message people in this country",
    explanation: 'Meta restricts your account from messaging people in some countries.',
  },
  {
    codes: ['133010', '131045', '33'],
    anchor: 'code-133010',
    page: 'account',
    reason: "your number isn't registered for sending",
    explanation: "A registration problem at Meta. If the WhatsApp page shows it as Failed, retry there; if not, contact us. For 133010/131045, campaigns on this number pause.",
  },
  {
    codes: ['131037'],
    anchor: 'code-131037',
    page: 'account',
    reason: "your test number's display name isn't approved",
    explanation: 'Meta needs an approved display name before a 555 test number can send. Change it in WhatsApp Manager. Running campaigns on this number pause.',
  },
  {
    codes: ['190', '0', '10', '3', '131005', '200'],
    anchor: 'code-190',
    page: 'account',
    reason: 'UpChatz lost access to your WhatsApp account',
    explanation: 'Meta no longer accepts the connection. Connect the number again on the WhatsApp page.',
  },
  // Payment.
  {
    codes: ['131042'],
    anchor: 'code-131042',
    page: 'account',
    reason: 'there is a problem with your payment method at Meta',
    explanation: 'Add or fix the payment method at Meta, or add funds if you pay by UPI. Running campaigns pause until you resume them.',
  },
  // A temporary problem at Meta.
  {
    codes: ['131000', '131016', '133004', '1', '2'],
    anchor: 'code-131000',
    page: 'meta-problem',
    reason: 'a temporary problem at Meta',
    explanation: "Meta couldn't send it because of a problem on its side. Try again in a little while.",
  },
  // "Cloud API message throughput has been reached": messages a second per number (Meta's throughput
  // page: 80 by default, 20 for a number also used in the WhatsApp Business app; incoming messages count).
  {
    codes: ['130429'],
    anchor: 'code-130429',
    page: 'meta-problem',
    reason: 'Meta said your number reached its message speed limit (throughput)',
    explanation: 'It can also happen when another app uses the number. Wait, test one message, then resend only to the failed contacts.',
  },
  // Request limits, not sending speed: 80007 the WhatsApp Business Account's, 4 the app's. 17, 32
  // and 613 are Graph API request limits that aren't on the WhatsApp error page.
  {
    codes: ['80007', '4', '17', '32', '613'],
    anchor: 'code-80007',
    page: 'meta-problem',
    reason: "Meta limited how many requests your account or UpChatz's app can make",
    explanation: 'Meta counts requests to its API, not only messages. Wait a while, then try again.',
  },
  {
    codes: ['131057'],
    anchor: 'code-131057',
    page: 'meta-problem',
    reason: 'your WhatsApp Business Account is in maintenance',
    explanation: 'Meta is working on the account, for example raising its sending speed. Running campaigns on this account pause until you resume them.',
  },
  // Stopped by UpChatz before it reached WhatsApp (apps.inbox.sending, campaigns.tasks).
  {
    codes: ['plan_ended'],
    anchor: 'plan-ended',
    page: 'stopped-by-upchatz',
    reason: 'your plan had ended',
    explanation: 'Choose a plan to send messages again.',
    outcome: 'not_sent',
  },
  // Stopped at dispatch for a message sent with the developer API (apps.developer_api).
  {
    codes: ['template_now_marketing'],
    anchor: 'template-now-marketing',
    page: 'stopped-by-upchatz',
    reason: 'Meta now treats the template as marketing',
    explanation: 'The API sends it only on plans with campaigns, and only to people who agreed to offers.',
    outcome: 'not_sent',
  },
  {
    codes: ['feature_not_available'],
    anchor: 'plan-lost-campaigns',
    page: 'stopped-by-upchatz',
    reason: 'your plan no longer includes campaigns, which marketing templates sent with the API need',
    explanation: 'Change to a plan with campaigns, or send a utility template.',
    outcome: 'not_sent',
  },
  {
    codes: ['template_not_supported'],
    anchor: 'api-template-not-supported',
    page: 'stopped-by-upchatz',
    reason: 'the API can’t send this template any more',
    explanation: 'Meta moved it to a category the API can’t send, such as authentication. Use another template.',
    outcome: 'not_sent',
  },
  {
    codes: ['api_key_cancelled'],
    anchor: 'api-key-cancelled',
    page: 'stopped-by-upchatz',
    reason: 'the API key was cancelled before it went out',
    explanation: 'Send it again with a key that is still active.',
    outcome: 'not_sent',
  },
  {
    codes: ['trial_required'],
    anchor: 'trial-required',
    page: 'stopped-by-upchatz',
    reason: "the trial or a plan wasn't paid yet",
    explanation: 'Start your trial or choose a plan to send messages.',
    outcome: 'not_sent',
  },
  {
    codes: ['whatsapp_not_connected'],
    anchor: 'not-connected',
    page: 'stopped-by-upchatz',
    reason: 'no WhatsApp number was connected',
    explanation: 'Connect a number on the WhatsApp page, then send again.',
    outcome: 'not_sent',
  },
  {
    codes: ['phone_number_not_registered'],
    anchor: 'code-133010',
    page: 'account',
    reason: "your number wasn't ready to send",
    explanation: 'Finish connecting the number on the WhatsApp page, then send again.',
    outcome: 'not_sent',
  },
  {
    codes: ['outside_service_window'],
    anchor: 'code-131047',
    page: 'template',
    reason: 'the 24-hour customer service window had closed',
    explanation: 'Outside the window WhatsApp only allows approved template messages.',
    outcome: 'not_sent',
  },
  {
    codes: ['contact_opted_out'],
    anchor: 'opted-out',
    page: 'stopped-by-upchatz',
    reason: 'the customer opted out of your messages',
    explanation: 'UpChatz has an opt-out for this contact, for example after they replied STOP.',
    outcome: 'not_sent',
  },
  {
    codes: ['marketing_opt_in_required'],
    anchor: 'no-opt-in',
    page: 'stopped-by-upchatz',
    reason: 'no marketing opt-in is recorded',
    explanation: "Marketing templates need the customer's recorded agreement first.",
    outcome: 'not_sent',
  },
  {
    codes: ['template_not_approved'],
    anchor: 'template-not-approved',
    page: 'stopped-by-upchatz',
    reason: "the template isn't approved",
    explanation: 'Only templates Meta has approved can be sent. Check its status in Templates.',
    outcome: 'not_sent',
  },
  {
    codes: ['media_unavailable', 'header_file_missing'],
    anchor: 'file-missing',
    page: 'stopped-by-upchatz',
    reason: "the file was deleted or couldn't be read",
    explanation: 'Upload the file again and send a new message, or a new campaign for these contacts.',
    outcome: 'not_sent',
  },
  {
    codes: ['invalid_parameters'],
    anchor: 'values-dont-fit',
    page: 'stopped-by-upchatz',
    reason: "a value for this contact's message didn't fit the template",
    explanation: "Check the contact's details and the fallback values.",
    outcome: 'not_sent',
  },
  {
    codes: ['invalid_offer_code'],
    anchor: 'offer-code',
    page: 'stopped-by-upchatz',
    reason: "this contact's offer code is empty, longer than 20 characters or has spaces",
    explanation: "Fix the contact's code or the fallback.",
    outcome: 'not_sent',
  },
  {
    codes: ['network_unknown'],
    anchor: 'not-confirmed',
    page: 'stopped-by-upchatz',
    reason: "UpChatz couldn't confirm it was sent",
    explanation:
      "The connection to Meta broke while sending, so UpChatz didn't send it again by itself. Ask the customer before you send it again.",
    outcome: 'unconfirmed',
  },
  {
    codes: ['invalid_response'],
    anchor: 'not-confirmed',
    page: 'stopped-by-upchatz',
    reason: "Meta's answer didn't confirm the message was sent",
    explanation: "UpChatz didn't send it again by itself. Ask the customer before you send it again.",
    outcome: 'unconfirmed',
  },
  // UpChatz codes with no section of their own: the guide's "Another code" section (contact us).
  {
    codes: ['invalid'],
    anchor: OTHER_CODE_ANCHOR,
    page: 'overview',
    reason: "UpChatz couldn't prepare this message",
    explanation: 'Contact us with the time it happened, and we will check it.',
    outcome: 'not_sent',
  },
  {
    codes: ['graph_error'],
    anchor: OTHER_CODE_ANCHOR,
    page: 'overview',
    reason: 'Meta refused it without giving a code',
    explanation: 'Try again later. If it keeps happening, contact us.',
    outcome: 'not_sent',
  },
]

const byCode = new Map(failureCodes.flatMap((entry) => entry.codes.map((code) => [code, entry] as const)))

/** The entry explaining `code`, or undefined for a code not listed. Meta's permission codes 200-299 share code 190's entry. */
export function failureCodeInfo(code: string | null | undefined): FailureCode | undefined {
  if (!code) return undefined
  const entry = byCode.get(code)
  if (entry) return entry
  const number = /^\d+$/.test(code) ? Number(code) : NaN
  return number >= 200 && number <= 299 ? byCode.get('190') : undefined
}

/** True when UpChatz stopped the message itself: no WhatsApp or Meta code to show. */
export function isUpchatzCode(code: string | null | undefined): boolean {
  const outcome = failureCodeInfo(code)?.outcome
  return outcome !== undefined && outcome !== 'not_delivered'
}

/** The help guide's section for `code`: its own, or "Another code" for codes not listed. */
export function failureHelpAnchor(code: string | null | undefined): string {
  return failureCodeInfo(code)?.anchor ?? OTHER_CODE_ANCHOR
}

/** The help page with the section for `code` (`failureHelpAnchor`): its cause's page, or the overview. */
export function failureHelpSlug(code: string | null | undefined): string {
  return FAILURE_PAGES[failureCodeInfo(code)?.page ?? 'overview']
}

/** "Not delivered: the number isn't on WhatsApp …" for a known code. */
export function failureSummary(entry: FailureCode): string {
  switch (entry.outcome ?? 'not_delivered') {
    case 'not_sent':
      return `Not sent: ${entry.reason}`
    case 'unconfirmed':
      return `${capitalize(entry.reason)}.`
    default:
      return `Not delivered: ${entry.reason}.`
  }
}

/** The reason as a label of its own, for lists: "Meta held this message back …", "Not sent: …". */
export function failureLabelOf(entry: FailureCode): string {
  return entry.outcome === 'not_sent' ? `Not sent: ${entry.reason}` : capitalize(entry.reason)
}

function capitalize(text: string) {
  return text ? text[0].toUpperCase() + text.slice(1) : text
}
