// The help centre's single list of topics and guides. The menu, the home page, search, Previous and
// Next, the prerendered pages (entry-server.tsx), their head tags and the sitemap test all read it.
// Adding a guide = one entry here + one `articles/<slug>.tsx` file and a line in public/sitemap.xml.
// A guide too long for one page is split into a group: its main page (the old address, so links and
// search results stay good) and pages with `parent` set to it, right after it in this list. Sections
// that moved off the main page are listed in its `moved`: old links forward to their new page.
// Copy rules: never call the trial free; no prices or trial length here (they come from the API);
// "Meta Tech Provider" only; Meta's rules hedged.

import { FAILURE_GUIDE_SLUG, FAILURE_PAGES, failureCodes } from '../../components/app/whatsapp/failureCodes'
import { DEVELOPER_API_ERRORS } from '../../config/developerApiErrors'

export type TopicId =
  | 'get-started'
  | 'set-up-meta'
  | 'connect-number'
  | 'payments'
  | 'start-messaging'
  | 'developer-api'
  | 'grow-and-fix'

export type HelpTopic = { id: TopicId; title: string }

/** A heading inside a guide: its `id` is the anchor, used by "On this page" and search. */
export type GuideHeading = { id: string; title: string }

export type GuideStatus = 'draft' | 'published'

export type HelpGuide = {
  /** The guide's address: `/help/<slug>/`. Flat, so moving a guide to another topic breaks no link. */
  slug: string
  /** The page heading. */
  title: string
  /** Shorter label for the menu and Previous/Next, when the title is long. */
  menuTitle?: string
  /** The `<title>` text before " | UpChatz Help", when the title is too long for search results. */
  metaTitle?: string
  /** One line under the title; also the meta description (at most 155 characters). */
  description: string
  topic: TopicId
  /** Words a beginner might type, for search: "OTP", "card", "forgot password". */
  keywords: string[]
  /**
   * `published`: indexed and in the sitemap. `draft`: the page is built but marked noindex and left out
   * of the sitemap, for a guide not ready for search engines yet.
   */
  status: GuideStatus
  /** ISO date the steps were last checked against the product, e.g. "2026-12-25". */
  lastChecked?: string
  /** The guide's sections in page order. Each must render with this id. */
  headings: GuideHeading[]
  /**
   * Who the page is written for, shown under the description as "Written for …": "the business owner",
   * "your developer". Lower case, no full stop.
   */
  audience?: string
  /**
   * For a page of a split guide: the slug of the group's main page. The menu and the help home show it
   * under that page; it sits right after the main page (or its other pages) in `helpGuides`.
   */
  parent?: string
  /**
   * Anchors that used to be on this page and moved to another one: `id` → `slug` (the same id there)
   * or `slug#id`. An effect forwards `/help/<this>/#id` to the new page, and the page keeps an element
   * with each id (`MovedTargets`, or `GroupPages` on a main page), so the link lands near a link to the
   * new page even without JavaScript.
   */
  moved?: Record<string, string>
}

export const helpTopics: HelpTopic[] = [
  { id: 'get-started', title: 'Get started' },
  { id: 'set-up-meta', title: 'Set up Meta' },
  { id: 'connect-number', title: 'Connect your number' },
  { id: 'payments', title: 'Payments' },
  { id: 'start-messaging', title: 'Start messaging' },
  { id: 'developer-api', title: 'Developer API' },
  { id: 'grow-and-fix', title: 'Grow and fix' },
]

/** The sections of the old one-page developer guide (bd5fe15) and the page each moved to. */
const API_MOVED: Record<string, string> = {
  'create-key': 'api-create-key',
  'template-categories': 'api-templates-and-permission',
  permission: 'api-templates-and-permission',
  send: 'api-send-message',
  reference: 'api-send-message',
  results: 'api-activity-and-limits',
  limits: 'api-activity-and-limits',
  errors: 'api-error-codes',
  'key-safe': 'api-key-security',
  'key-leaked': 'api-key-security',
}

/** The failed-message guide's group headings (its sections before the split) and the page each is on now. */
const FAILURE_GROUP_PAGES: Record<string, string> = {
  customer: FAILURE_PAGES.customer,
  'marketing-rules': FAILURE_PAGES['marketing-rules'],
  template: FAILURE_PAGES.template,
  'your-account': FAILURE_PAGES.account,
  payment: FAILURE_PAGES.account,
  'stopped-by-upchatz': FAILURE_PAGES['stopped-by-upchatz'],
  'meta-problem': FAILURE_PAGES['meta-problem'],
}

/** Meta's codes of an entry that get an anchor `#code-<code>` on its page (UpChatz's own codes have none). */
function metaCodes(entry: (typeof failureCodes)[number]): readonly string[] {
  return (entry.outcome ?? 'not_delivered') === 'not_delivered' ? entry.codes : []
}

/**
 * Every anchor the one-page failed-message guide had, moved to the page of its cause: the group
 * headings, each code's section (`#code-131049`, `#plan-ended`) and each of Meta's codes (`#code-368`).
 */
const FAILURE_MOVED: Record<string, string> = Object.fromEntries([
  ...Object.entries(FAILURE_GROUP_PAGES),
  ...failureCodes
    .filter((entry) => entry.page !== 'overview')
    .flatMap((entry) => [entry.anchor, ...metaCodes(entry).map((code) => `code-${code}`)].map((id): [string, string] => [id, FAILURE_PAGES[entry.page]])),
])

/** Meta's numbered codes explained on a failed-message page, for search (one- and two-digit ones only add noise). */
function failureKeywords(page: keyof typeof FAILURE_PAGES): string[] {
  return [...new Set(failureCodes.filter((entry) => entry.page === page).flatMap(metaCodes))].filter((code) => code.length >= 3)
}

/** In reading order: topic by topic, as the menu shows them. Previous and Next follow this order. */
export const helpGuides: HelpGuide[] = [
  {
    slug: 'how-setup-works',
    title: 'How setup works',
    description:
      'The whole path from no Meta account to your first WhatsApp message with UpChatz: the steps in order, what to keep ready and what costs money.',
    topic: 'get-started',
    keywords: ['start', 'begin', 'overview', 'steps', 'what do I need', 'requirements', 'how long', 'cost', 'price', 'new'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'what-you-need', title: 'What to keep ready' },
      { id: 'steps-in-order', title: 'The steps in order' },
      { id: 'what-costs-money', title: 'What costs money' },
      { id: 'how-long', title: 'How long it takes' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'create-upchatz-account',
    title: 'Create your UpChatz account and confirm your email',
    menuTitle: 'Create your account',
    metaTitle: 'Create your UpChatz account',
    description:
      'Sign up for UpChatz, set up your workspace and confirm your email address. What you can already do before you start the paid trial.',
    topic: 'get-started',
    keywords: [
      'sign up',
      'signup',
      'register',
      'registration',
      'new account',
      'password',
      'forgot password',
      'reset password',
      'email',
      'confirm email',
      'verify email',
      'verification link',
      'resend email',
      'log in',
      'login',
      'workspace',
      'business name',
      'time zone',
    ],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'create-account', title: 'Create your account' },
      { id: 'confirm-email', title: 'Confirm your email' },
      { id: 'before-the-trial', title: 'What you can do before the trial' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'words-explained',
    title: 'Words you will see',
    description:
      'Plain explanations of the words used during setup: business portfolio, WhatsApp Business Account, display name, template, opt-in and more.',
    topic: 'get-started',
    keywords: ['glossary', 'meaning', 'terms', 'what is', 'WABA', 'portfolio', 'business manager', 'template', 'opt-in', 'display name', 'workspace'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'meta-words', title: 'Meta’s words' },
      { id: 'whatsapp-words', title: 'WhatsApp words' },
      { id: 'upchatz-words', title: 'UpChatz words' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'facebook-account',
    title: 'Create or prepare your Facebook account',
    menuTitle: 'Your Facebook account',
    description:
      'You log in to Meta with a Facebook account to connect WhatsApp. How to create one, or check the one you already have and keep it secure.',
    topic: 'set-up-meta',
    keywords: ['facebook', 'fb', 'personal account', 'profile', 'log in', 'login', 'two-factor', '2FA', 'security', 'password'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'create-account', title: 'Create a Facebook account' },
      { id: 'two-factor', title: 'Turn on two-factor authentication' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'meta-business-portfolio',
    title: 'Create a Meta business portfolio',
    menuTitle: 'Business portfolio',
    description:
      'A business portfolio, once called Business Manager, holds your WhatsApp Business Account. How to create one or find the one you already have.',
    topic: 'set-up-meta',
    keywords: ['business manager', 'business suite', 'portfolio', 'meta business', 'create business', 'business account'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'create-portfolio', title: 'Create a business portfolio' },
      { id: 'already-have-one', title: 'If you already have one' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'meta-business-details',
    title: 'Add your business details',
    menuTitle: 'Business details',
    description:
      'Add your business name, address, website and email to your Meta business portfolio, written the same way as on your business documents.',
    topic: 'set-up-meta',
    keywords: ['business info', 'address', 'website', 'legal name', 'business email', 'GST', 'details'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'edit-details', title: 'Add or edit your details' },
      { id: 'match-documents', title: 'Make them match your documents' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'choose-phone-number',
    title: 'Choose the right phone number',
    menuTitle: 'Choose a phone number',
    description:
      'Which phone number to connect to the WhatsApp Business Platform: a new number or one you have, mobile or landline, and how it gets its code.',
    topic: 'connect-number',
    keywords: ['phone', 'number', 'SIM', 'mobile', 'landline', 'new number', 'OTP', 'code', 'SMS', 'voice call'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'what-works', title: 'Which numbers work' },
      { id: 'check-number', title: 'Check your number' },
      { id: 'landline', title: 'Landline and toll-free numbers' },
      { id: 'how-many', title: 'How many numbers you can connect' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'number-already-on-whatsapp',
    title: 'Free up a number already on WhatsApp or another provider',
    menuTitle: 'Number already on WhatsApp',
    metaTitle: 'Free up a number already on WhatsApp',
    description:
      'Your number is on the WhatsApp app or with another provider? How to back up your chats and free the number before you connect it.',
    topic: 'connect-number',
    keywords: ['already registered', 'already in use', 'delete account', 'backup', 'chats', 'move number', 'another provider', 'WhatsApp Business app', 'migrate'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'choose', title: 'Choose what to do' },
      { id: 'use-another-number', title: 'Use another number' },
      { id: 'delete-whatsapp-account', title: 'Free the number from the WhatsApp app' },
      { id: 'another-provider', title: 'A number with another provider' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'connect-whatsapp-number',
    title: 'Connect your number to UpChatz',
    menuTitle: 'Connect it to UpChatz',
    description:
      'Connect your WhatsApp number from the UpChatz dashboard through Meta’s signup window: add the number, enter the code and choose your business.',
    topic: 'connect-number',
    keywords: ['embedded signup', 'connect', 'link number', 'OTP', 'verification code', 'popup', 'WhatsApp number', 'register number', 'Continue with Facebook', 'Meta window'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'open-connect', title: 'Open Connect WhatsApp' },
      { id: 'meta-window', title: 'Finish Meta’s signup window' },
      { id: 'after-connecting', title: 'After you connect' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'whatsapp-display-name',
    title: 'Choose a display name Meta accepts',
    menuTitle: 'Display name',
    description:
      'The display name is the business name customers see in WhatsApp. How to choose one that matches your business and passes Meta’s review.',
    topic: 'connect-number',
    keywords: ['name', 'display name', 'business name', 'rejected', 'name review', 'change name'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'rules', title: 'Meta’s rules for display names' },
      { id: 'examples', title: 'Examples' },
      { id: 'check-status', title: 'Check the review' },
      { id: 'change-name', title: 'Change the display name' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'meta-payment-method',
    title: 'Add a payment method at Meta',
    menuTitle: 'Payment method at Meta',
    description:
      'Meta bills its message charges to your own WhatsApp Business Account. How to add a card or another payment method in Meta’s billing settings.',
    topic: 'payments',
    keywords: ['card', 'credit card', 'debit card', 'payment method', 'billing', 'Meta charges', 'message charges', 'fees', 'invoice', 'UPI', 'prepaid', 'balance', 'add funds', 'RuPay', 'paid twice', 'pay again', 'money missing', 'refund', 'UPI transaction', 'available funds'],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'choose-upi-or-card', title: 'UPI prepaid or card' },
      { id: 'add-card', title: 'Add a card' },
      { id: 'add-upi', title: 'Add funds by UPI' },
      { id: 'without-payment', title: 'Without a payment method' },
      { id: 'paid-twice', title: 'Paid twice, or can’t find your money?' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'upchatz-trial-and-plans',
    title: 'Your UpChatz trial and plan',
    menuTitle: 'Trial and plans',
    description:
      'How the paid trial works, the lower first month that follows it, and how auto-pay renews your UpChatz plan until you cancel.',
    topic: 'payments',
    keywords: ['trial', 'price', 'plan', 'auto-pay', 'autopay', 'UPI', 'card', 'subscription', 'cancel', 'first month', 'discount', 'Razorpay', 'billing'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'how-it-works', title: 'How the trial works' },
      { id: 'start-trial', title: 'Start the trial' },
      { id: 'choose-plan', title: 'Choose a plan' },
      { id: 'auto-pay', title: 'How auto-pay works' },
      { id: 'cancel', title: 'Cancel your plan' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'first-message',
    title: 'Send and receive your first message',
    menuTitle: 'Your first message',
    description:
      'Test your connected number: message it from your own phone, reply from the UpChatz inbox, and learn when a message needs an approved template.',
    topic: 'start-messaging',
    keywords: ['inbox', 'send', 'reply', 'test', 'first message', 'template', '24 hours', 'chat', 'test', 'customer service window', 'Send template'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'test-message', title: 'Send yourself a test message' },
      { id: 'service-window', title: 'The 24-hour window' },
      { id: 'templates', title: 'Start a conversation with a template' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'messaging-limit',
    title: 'How many customers can I message in a day?',
    menuTitle: 'Your messaging limit',
    description:
      'Meta limits how many different customers you can message outside an open chat in 24 hours. See what is left, when room comes back and how to raise it.',
    topic: 'start-messaging',
    keywords: [
      'messaging limit',
      'sending limit',
      'limit',
      'daily limit',
      'how many messages',
      'how many customers',
      'per day',
      '24 hours',
      'tier',
      '250',
      '2000',
      'unlimited',
      'used up',
      'remaining',
      'increase limit',
      'raise limit',
      'campaign paused',
      '131048',
      '131064',
      '131049',
    ],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [
      { id: 'what-it-is', title: 'What the messaging limit is' },
      { id: 'levels', title: 'The limit levels' },
      { id: 'see-whats-left', title: 'See how much is left' },
      { id: 'comes-back', title: 'When room comes back' },
      { id: 'raise', title: 'How to raise your limit' },
      { id: 'when-meta-restricts', title: 'When Meta limits or restricts sending' },
      { id: 'per-person-limit', title: 'The per-person marketing limit (131049)' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'developer-api',
    title: 'Send WhatsApp messages from your website',
    menuTitle: 'API overview',
    description:
      'Use the UpChatz API to send an approved WhatsApp template from your own server, such as a welcome message when someone signs up.',
    topic: 'developer-api',
    audience: 'the business owner, and the developer who adds it to your website',
    keywords: ['API', 'developer', 'developer API', 'website', 'app', 'sign up', 'signup', 'welcome message', 'register', 'integration', 'server'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'before-you-start', title: 'Before you start' },
      { id: 'how-it-works', title: 'How it works' },
      { id: 'pages', title: 'The guide, page by page' },
    ],
    moved: API_MOVED,
  },
  {
    slug: 'api-create-key',
    title: 'Create an API key and keep it on your server',
    menuTitle: 'Create a key',
    description:
      'Create an API key on the UpChatz API page, save it in your server’s settings (it’s shown only once), and replace a key later without a gap.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'the business owner: an owner or admin of the workspace',
    keywords: ['API key', 'key', 'create key', 'new key', 'environment variable', 'UPCHATZ_API_KEY', 'replace key', 'several keys', 'email'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'create-key', title: 'Create an API key' },
      { id: 'replace-key', title: 'Replace a key without a gap' },
    ],
  },
  {
    slug: 'api-templates-and-permission',
    title: 'Choose the template and ask for permission',
    menuTitle: 'Template and permission',
    description:
      'Which templates the API can send, utility or marketing, why Meta decides the category, and how to ask people for permission on your sign-up form.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'the business owner',
    keywords: ['template', 'utility', 'marketing', 'category', 'authentication', 'opt-in', 'permission', 'consent', 'checkbox', 'whatsapp_permission', 'marketing_permission', 'offers', 'STOP'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'template-categories', title: 'Choose the template' },
      { id: 'category', title: 'Meta decides the category' },
      { id: 'permission', title: 'Ask for permission' },
    ],
  },
  {
    slug: 'api-send-message',
    title: 'Send a message with the API',
    menuTitle: 'Send a message',
    description:
      'The request your server sends, with cURL, Node.js, PHP and Python examples, the answer it gets, and how to retry safely with the same reference.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'your developer',
    keywords: ['send', 'request', 'POST', 'code', 'example', 'cURL', 'Node', 'Node.js', 'PHP', 'Python', 'JSON', 'reference', 'retry', 'duplicate', 'replayed', '202', 'X-Request-Id', 'from_number'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'send', title: 'Send the message' },
      { id: 'response', title: 'What the API answers' },
      { id: 'reference', title: 'Retry safely with the same reference' },
    ],
  },
  {
    slug: 'api-activity-and-limits',
    title: 'See what happened, and the API’s limits',
    menuTitle: 'Activity and limits',
    description:
      'The Activity tab shows every API request, its result and the IP address it came from. The per-minute and daily limits, and what happens over them.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'the business owner and your developer',
    keywords: ['activity', 'results', 'delivered', 'IP address', 'new IP address', 'limit', 'daily limit', 'rate limit', 'per minute', '429', 'Retry-After', 'last used'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'results', title: 'See what happened' },
      { id: 'ip-addresses', title: 'IP addresses' },
      { id: 'limits', title: 'Limits' },
    ],
  },
  {
    slug: 'api-error-codes',
    title: 'UpChatz API error codes',
    menuTitle: 'Error codes',
    description:
      'Every error code the UpChatz API answers with, what it means and what to do, by HTTP status, and the codes of accepted messages that weren’t sent.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'your developer',
    keywords: ['error', 'error code', 'errors', 'HTTP status', '400', '401', '404', '409', '411', '413', '415', '429', '500', 'request_id', ...DEVELOPER_API_ERRORS.map((error) => error.code)],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'errors', title: 'How errors look' },
      { id: 'status-400', title: '400: something in the request is wrong' },
      { id: 'status-401', title: '401: the key' },
      { id: 'status-404', title: '404: not found' },
      { id: 'status-409', title: '409: can’t send right now' },
      { id: 'status-body', title: '411, 413 and 415: the request’s form' },
      { id: 'status-429', title: '429: too many requests' },
      { id: 'status-500', title: '500: our side' },
      { id: 'after-accepted', title: 'Accepted, then not sent' },
    ],
  },
  {
    slug: 'api-key-security',
    title: 'Keep your API key safe',
    menuTitle: 'Key safety',
    description:
      'Keep your UpChatz API key on your server only. What to do first if a key leaked, and when a key shows Creator has left.',
    topic: 'developer-api',
    parent: 'developer-api',
    audience: 'the business owner',
    keywords: ['security', 'safe', 'secret', 'key leaked', 'leak', 'stolen', 'cancel key', 'Cancel key', 'Creator has left', 'HTTPS', 'Authorization header'],
    status: 'published',
    lastChecked: '2027-01-02',
    headings: [
      { id: 'key-safe', title: 'Keep the key safe' },
      { id: 'key-leaked', title: 'My key leaked' },
      { id: 'creator-left', title: 'A key shows Creator has left' },
    ],
  },
  {
    slug: 'meta-business-verification',
    title: 'Verify your business with Meta',
    menuTitle: 'Business verification',
    description:
      'Under Meta’s current rules, business verification can raise your WhatsApp messaging limits. Which documents to keep ready and how to apply.',
    topic: 'grow-and-fix',
    keywords: ['verify', 'verification', 'documents', 'GST certificate', 'Udyam', 'limits', 'messaging limit', 'verified badge'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'do-you-need-it', title: 'Do you need it?' },
      { id: 'documents', title: 'Documents to keep ready' },
      { id: 'verify', title: 'Verify your business' },
      { id: 'after', title: 'After you apply' },
      { id: 'problems', title: 'If something doesn’t work' },
      { id: 'next', title: 'What to do next' },
    ],
  },
  {
    slug: 'setup-problems',
    title: 'Fix common setup problems',
    menuTitle: 'Setup problems',
    description:
      'Answers to the problems people meet most during setup: the code doesn’t arrive, the number is already in use, the display name was rejected and more.',
    topic: 'grow-and-fix',
    keywords: ['problem', 'error', 'not working', 'stuck', 'failed', 'OTP not received', 'code not received', 'rejected', 'help', 'PIN', 'two-step verification', '133005', '3441070', 'pop-up'],
    status: 'published',
    lastChecked: '2026-12-25',
    headings: [
      { id: 'signing-up', title: 'Signing up and connecting' },
      { id: 'number-and-code', title: 'The number and its code' },
      { id: 'name-and-payments', title: 'Display name and payments' },
      { id: 'sending', title: 'Sending messages' },
      { id: 'next', title: 'Not listed here?' },
    ],
  },
  {
    slug: FAILURE_GUIDE_SLUG,
    title: 'Why a WhatsApp message failed',
    menuTitle: 'Why a message failed',
    description:
      'A message shows Not delivered or Not sent? Find its code to see what it means, whether you can send it again and who can fix it.',
    topic: 'grow-and-fix',
    keywords: [
      'failed',
      'failed message',
      'not delivered',
      'undelivered',
      'not sent',
      'error',
      'error code',
      'code',
      'reason',
      'red message',
      'resend',
      'charged',
    ],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [
      { id: 'find-your-code', title: 'Find your code' },
      { id: 'other-code', title: 'Another code, or no code' },
    ],
    moved: FAILURE_MOVED,
  },
  {
    slug: FAILURE_PAGES.customer,
    title: 'Message failed: the customer’s number or phone',
    menuTitle: 'The customer’s number',
    metaTitle: 'Failed: the customer’s number or phone',
    description:
      'Failed because of the customer’s number or phone: not on WhatsApp, their WhatsApp can’t show the message, or they stopped marketing messages.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['not on WhatsApp', 'wrong number', 'customer', 'phone', 'old WhatsApp', 'terms', 'stopped marketing', 'own number', ...failureKeywords('customer')],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [{ id: 'customer', title: 'The customer’s number or phone' }],
  },
  {
    slug: FAILURE_PAGES['marketing-rules'],
    title: 'Message failed: Meta’s marketing rules',
    menuTitle: 'Meta’s marketing rules',
    metaTitle: 'Failed: Meta’s marketing rules',
    description:
      'Meta held a marketing message back: to keep engagement healthy, as part of a test Meta runs, or because some templates were in the wrong category.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['marketing', 'marketing limit', 'per-user limit', 'held back', 'experiment', 'test', 'engagement', ...failureKeywords('marketing-rules')],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [{ id: 'marketing-rules', title: 'Meta’s marketing rules' }],
  },
  {
    slug: FAILURE_PAGES.template,
    title: 'Message failed: the 24-hour window, the template or the message',
    menuTitle: 'Template or message',
    metaTitle: 'Failed: 24-hour window, template or message',
    description:
      'Failed because the 24-hour window had passed, the template was missing, paused or didn’t fit its values, or Meta didn’t accept part of the message.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['24 hours', 'customer service window', 'template', 'template paused', 'template rejected', 'variables', 'parameters', 'media', 'file', ...failureKeywords('template')],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [{ id: 'template', title: 'The 24-hour window, the template or the message' }],
  },
  {
    slug: FAILURE_PAGES.account,
    title: 'Message failed: your number, account or payment',
    menuTitle: 'Number, account or payment',
    metaTitle: 'Failed: your number, account or payment',
    description:
      'Failed because of your side at Meta: your number is limited, restricted or not registered, the connection to UpChatz ended, or Meta couldn’t charge you.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['spam', 'blocked', 'restricted', 'account locked', 'not registered', 'connection', 'payment', 'charge', ...failureKeywords('account')],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [
      { id: 'your-account', title: 'Your number or account' },
      { id: 'payment', title: 'Payment at Meta' },
    ],
  },
  {
    slug: FAILURE_PAGES['stopped-by-upchatz'],
    title: 'Not sent: stopped by UpChatz',
    menuTitle: 'Stopped by UpChatz',
    description:
      'Messages that show Not sent and no code: UpChatz stopped them before WhatsApp, for example because the plan ended or the contact opted out.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['not sent', 'stopped', 'plan ended', 'opted out', 'no opt-in', 'trial', 'API', 'not connected', 'not confirmed'],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [{ id: 'stopped-by-upchatz', title: 'Stopped by UpChatz' }],
  },
  {
    slug: FAILURE_PAGES['meta-problem'],
    title: 'Message failed: a temporary problem at Meta',
    menuTitle: 'A problem at Meta',
    metaTitle: 'Failed: a temporary problem at Meta',
    description:
      'Failed because of a problem at Meta: an error on its side, your number’s speed limit, too many requests, or Meta working on your account.',
    topic: 'grow-and-fix',
    parent: FAILURE_GUIDE_SLUG,
    keywords: ['Meta down', 'temporary', 'try again', 'speed limit', 'throughput', 'too many requests', 'rate limit', ...failureKeywords('meta-problem')],
    status: 'published',
    lastChecked: '2026-12-31',
    headings: [{ id: 'meta-problem', title: 'A temporary problem at Meta' }],
  },
]

/** The guide at `slug`, or undefined. */
export function guideBySlug(slug: string): HelpGuide | undefined {
  return helpGuides.find((guide) => guide.slug === slug)
}

export function topicById(id: TopicId): HelpTopic {
  const topic = helpTopics.find((item) => item.id === id)
  if (!topic) throw new Error(`help: unknown topic ${id}`)
  return topic
}

export function guidesInTopic(id: TopicId): HelpGuide[] {
  return helpGuides.filter((guide) => guide.topic === id)
}

/** The guides of a topic the menu and the help home list first: every guide that isn't a page of a split guide. */
export function mainGuidesInTopic(id: TopicId): HelpGuide[] {
  return guidesInTopic(id).filter((guide) => !guide.parent)
}

/** The pages split out of a guide, in reading order (none for a guide that isn't split). */
export function childGuides(slug: string): HelpGuide[] {
  return helpGuides.filter((guide) => guide.parent === slug)
}

/** The main page of the group `guide` belongs to: its parent, or itself. */
export function groupMain(guide: HelpGuide): HelpGuide {
  return (guide.parent && guideBySlug(guide.parent)) || guide
}

/** Every page of the group `guide` belongs to, main page first; a guide that isn't split is a group of one. */
export function groupOf(guide: HelpGuide): HelpGuide[] {
  const main = groupMain(guide)
  return [main, ...childGuides(main.slug)]
}

/** Where an anchor that moved off `guide` is now, or null: `#send` on the developer guide → api-send-message, `send`. */
export function movedTarget(guide: HelpGuide, id: string): { slug: string; hash: string } | null {
  const target = guide.moved?.[id]
  if (!target) return null
  const [slug, hash] = target.split('#')
  return { slug, hash: hash || id }
}

/** The ids that moved off `guide` to the page `slug`. */
export function movedTo(guide: HelpGuide, slug: string): string[] {
  return Object.keys(guide.moved ?? {}).filter((id) => movedTarget(guide, id)?.slug === slug)
}

/** The menu label of a guide. */
export function guideLabel(guide: HelpGuide) {
  return guide.menuTitle ?? guide.title
}

/** The guides before and after `slug` in reading order. */
export function neighbours(slug: string): { previous: HelpGuide | null; next: HelpGuide | null } {
  const index = helpGuides.findIndex((guide) => guide.slug === slug)
  if (index === -1) return { previous: null, next: null }
  return { previous: helpGuides[index - 1] ?? null, next: helpGuides[index + 1] ?? null }
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

/** "2026-12-25" as "25 December 2026". No Date or Intl: the prerender and the browser print the same text. */
export function formatCheckedDate(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  if (!match) throw new Error(`help: bad date ${iso}`)
  return `${Number(match[3])} ${MONTHS[Number(match[2]) - 1]} ${match[1]}`
}

/** Where `pathname` points inside the help centre: its home page, a guide, or nothing known. */
export type HelpRoute = { kind: 'home' } | { kind: 'guide'; guide: HelpGuide } | { kind: 'not-found' }

export function helpRouteFor(pathname: string, base: string = import.meta.env.BASE_URL): HelpRoute {
  const prefix = `${base}help`
  if (pathname !== prefix && !pathname.startsWith(`${prefix}/`)) return { kind: 'not-found' }
  const rest = pathname
    .slice(prefix.length)
    .replace(/^\/+/, '')
    .replace(/(^|\/)index\.html$/, '')
    .replace(/\/+$/, '')
  if (rest === '') return { kind: 'home' }
  const guide = rest.includes('/') ? undefined : guideBySlug(rest)
  return guide ? { kind: 'guide', guide } : { kind: 'not-found' }
}
