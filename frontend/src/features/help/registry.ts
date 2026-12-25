// The help centre's single list of topics and guides. The menu, the home page, search, Previous and
// Next, the prerendered pages (entry-server.tsx), their head tags and the sitemap test all read it.
// Adding a guide = one entry here + one `articles/<slug>.tsx` file, then `status: 'published'` and a
// line in public/sitemap.xml.
// Copy rules: never call the trial free; no prices or trial length here (they come from the API);
// "Meta Tech Provider" only; Meta's rules hedged.

export type TopicId = 'get-started' | 'set-up-meta' | 'connect-number' | 'payments' | 'start-messaging' | 'grow-and-fix'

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
   * `published`: written, indexed and in the sitemap. `draft`: the page exists with a "being written"
   * note, is marked noindex and stays out of the sitemap.
   */
  status: GuideStatus
  /** ISO date the steps were last checked against the product, e.g. "2026-12-25". Published guides only. */
  lastChecked?: string
  /** The guide's sections in page order. Published guides only: each must render with this id. */
  headings: GuideHeading[]
}

export const helpTopics: HelpTopic[] = [
  { id: 'get-started', title: 'Get started' },
  { id: 'set-up-meta', title: 'Set up Meta' },
  { id: 'connect-number', title: 'Connect your number' },
  { id: 'payments', title: 'Payments' },
  { id: 'start-messaging', title: 'Start messaging' },
  { id: 'grow-and-fix', title: 'Grow and fix' },
]

/** In reading order: topic by topic, as the menu shows them. Previous and Next follow this order. */
export const helpGuides: HelpGuide[] = [
  {
    slug: 'how-setup-works',
    title: 'How setup works',
    description:
      'The whole path from no Meta account to your first WhatsApp message with UpChatz: the steps in order, what to keep ready and what costs money.',
    topic: 'get-started',
    keywords: ['start', 'begin', 'overview', 'steps', 'what do I need', 'requirements', 'how long', 'cost', 'price', 'new'],
    status: 'draft',
    headings: [],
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
    status: 'draft',
    headings: [],
  },
  {
    slug: 'facebook-account',
    title: 'Create or prepare your Facebook account',
    menuTitle: 'Your Facebook account',
    description:
      'You log in to Meta with a Facebook account to connect WhatsApp. How to create one, or check the one you already have and keep it secure.',
    topic: 'set-up-meta',
    keywords: ['facebook', 'fb', 'personal account', 'profile', 'log in', 'login', 'two-factor', '2FA', 'security', 'password'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'meta-business-portfolio',
    title: 'Create a Meta business portfolio',
    menuTitle: 'Business portfolio',
    description:
      'A business portfolio, once called Business Manager, holds your WhatsApp Business Account. How to create one or find the one you already have.',
    topic: 'set-up-meta',
    keywords: ['business manager', 'business suite', 'portfolio', 'meta business', 'create business', 'business account'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'meta-business-details',
    title: 'Add your business details',
    menuTitle: 'Business details',
    description:
      'Add your business name, address, website and email to your Meta business portfolio, written the same way as on your business documents.',
    topic: 'set-up-meta',
    keywords: ['business info', 'address', 'website', 'legal name', 'business email', 'GST', 'details'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'choose-phone-number',
    title: 'Choose the right phone number',
    menuTitle: 'Choose a phone number',
    description:
      'Which phone number to connect to the WhatsApp Business Platform: a new number or one you have, mobile or landline, and how it gets its code.',
    topic: 'connect-number',
    keywords: ['phone', 'number', 'SIM', 'mobile', 'landline', 'new number', 'OTP', 'code', 'SMS', 'voice call'],
    status: 'draft',
    headings: [],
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
    status: 'draft',
    headings: [],
  },
  {
    slug: 'connect-whatsapp-number',
    title: 'Connect your number to UpChatz',
    menuTitle: 'Connect your number',
    description:
      'Connect your WhatsApp number from the UpChatz dashboard through Meta’s signup window: log in, choose your business, add the number, enter the code.',
    topic: 'connect-number',
    keywords: ['embedded signup', 'connect', 'link number', 'OTP', 'verification code', 'popup', 'WhatsApp number', 'register number'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'whatsapp-display-name',
    title: 'Choose a display name Meta accepts',
    menuTitle: 'Display name',
    description:
      'The display name is the business name customers see in WhatsApp. How to choose one that matches your business and passes Meta’s review.',
    topic: 'connect-number',
    keywords: ['name', 'display name', 'business name', 'rejected', 'name review', 'change name'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'meta-payment-method',
    title: 'Add a payment method at Meta',
    menuTitle: 'Payment method at Meta',
    description:
      'Meta bills its message charges to your own WhatsApp Business Account. How to add a card or another payment method in Meta’s billing settings.',
    topic: 'payments',
    keywords: ['card', 'credit card', 'debit card', 'payment method', 'billing', 'Meta charges', 'message charges', 'fees', 'invoice'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'upchatz-trial-and-plans',
    title: 'Your UpChatz trial and plan',
    menuTitle: 'Trial and plans',
    description:
      'How the paid trial works, the lower first month that follows it, and how auto-pay renews your UpChatz plan until you cancel.',
    topic: 'payments',
    keywords: ['trial', 'price', 'plan', 'auto-pay', 'autopay', 'UPI', 'card', 'subscription', 'cancel', 'first month', 'discount', 'Razorpay', 'billing'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'first-message',
    title: 'Send and receive your first message',
    menuTitle: 'Your first message',
    description:
      'Test your connected number: message it from your own phone, reply from the UpChatz inbox, and learn when a message needs an approved template.',
    topic: 'start-messaging',
    keywords: ['inbox', 'send', 'reply', 'test', 'first message', 'template', '24 hours', 'chat'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'meta-business-verification',
    title: 'Verify your business with Meta',
    menuTitle: 'Business verification',
    description:
      'Under Meta’s current rules, business verification can raise your WhatsApp messaging limits. Which documents to keep ready and how to apply.',
    topic: 'grow-and-fix',
    keywords: ['verify', 'verification', 'documents', 'GST certificate', 'Udyam', 'limits', 'messaging limit', 'verified badge'],
    status: 'draft',
    headings: [],
  },
  {
    slug: 'setup-problems',
    title: 'Fix common setup problems',
    menuTitle: 'Setup problems',
    description:
      'Answers to the problems people meet most during setup: the code doesn’t arrive, the number is already in use, the display name was rejected and more.',
    topic: 'grow-and-fix',
    keywords: ['problem', 'error', 'not working', 'stuck', 'failed', 'OTP not received', 'code not received', 'rejected', 'help'],
    status: 'draft',
    headings: [],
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
