// Single source for brand, contact details and plan copy (prices come from the API).
// Brand: UpChatz (upchatz.com).

const BASE_URL = import.meta.env.BASE_URL
/** URL segment of the standalone pricing calculator page: what people search for, so keep it stable. */
export const PRICING_CALCULATOR_SLUG = 'whatsapp-api-pricing-calculator'
/** URL segment of the WhatsApp Business API setup checklist page, prerendered like the calculator. */
export const SETUP_CHECKLIST_SLUG = 'whatsapp-api-setup-checklist'
/** URL segment of the help centre: `/help/` and one flat `/help/<guide>/` per guide, all prerendered. */
export const HELP_SLUG = 'help'
/** Where the dashboard lives when it is not this site (`VITE_APP_URL`, e.g. https://app.upchatz.com). */
const APP_BASE = import.meta.env.VITE_APP_URL ? `${import.meta.env.VITE_APP_URL.replace(/\/+$/, '')}/` : BASE_URL

/**
 * Legal details shown on the privacy policy and terms of service pages. The owner must fill every
 * field before launch: until then `legalReady` is false, the footer hides the legal links, and the
 * pages show a visible draft note and are marked `noindex`.
 */
export type LegalDetails = {
  /** Registered legal name of the business that operates UpChatz. */
  entityName: string
  registeredAddress: string
  /** Grievance officer under the Digital Personal Data Protection Act, 2023 and the IT Rules. */
  grievanceOfficer: { name: string; email: string }
  /** Date the current policy text takes effect, as displayed, e.g. "1 October 2026". */
  effectiveDate: string
  /** City whose courts have jurisdiction under the terms, e.g. "Bengaluru". */
  jurisdictionCity: string
  /**
   * Public business phone with country code, e.g. "+91 98765 43210". Optional: when set, the footer
   * and contact page show it with a call link and a "Chat on WhatsApp" link.
   */
  phone?: string
  /** GSTIN, shown in the footer and on the contact page once the business is GST-registered. */
  gstin?: string
}

const legal: LegalDetails = {
  entityName: 'Critictech Solutions Private Limited',
  registeredAddress:
    'No. 3/28, Ganesh Nagar, 1st Street, Maduravoyal, Tiruvallur, Chennai, Tamil Nadu 600095, India',
  grievanceOfficer: { name: 'Saravana Bhava', email: 'support@upchatz.com' },
  effectiveDate: '22 September 2026',
  jurisdictionCity: 'Chennai',
  phone: '+91 94981 55771',
}

export const site = {
  name: 'UpChatz',
  domain: 'upchatz.com',
  email: {
    sales: 'sales@upchatz.com',
    support: 'support@upchatz.com',
  },
  /**
   * Shows "Meta Tech Provider" in the hero's trust line. Set to false while that status isn't active;
   * the line then says only "Official WhatsApp Business API". Never claim Meta approval, partnership
   * or endorsement.
   */
  isMetaTechProvider: true as boolean,
  // GST on plan prices: 0 while UpChatz isn't GST-registered (the backend's BILLING_GST_ENABLED is
  // off). The dashboard follows the API's gst_rate_percent; this drives the landing and legal pages.
  gstRate: 0,
  links: {
    // Dashboard routes: on the dashboard host (VITE_APP_URL) or under this site's deploy base.
    login: `${APP_BASE}app/login`,
    signup: `${APP_BASE}app/register`,
    contactSales: 'mailto:sales@upchatz.com',
    // Static pages. GitHub Pages serves them from `<page>/index.html` (see deploy-pages.yml).
    privacy: `${BASE_URL}privacy/`,
    // Prerendered SEO page (scripts/prerender.mjs writes `<slug>/index.html`).
    pricingCalculator: `${BASE_URL}${PRICING_CALCULATOR_SLUG}/`,
    setupChecklist: `${BASE_URL}${SETUP_CHECKLIST_SLUG}/`,
    help: `${BASE_URL}${HELP_SLUG}/`,
    terms: `${BASE_URL}terms/`,
    contact: `${BASE_URL}contact/`,
  },
  legal,
  /** Navbar links: landing sections by `id` (hrefs from `sectionHref(id)`), or pages by `href`. */
  nav: [
    { label: 'Product', id: 'product' },
    { label: 'Sell on WhatsApp', id: 'seller' },
    { label: 'How it works', id: 'how-it-works' },
    { label: 'Pricing', id: 'pricing' },
    { label: 'Cost calculator', id: 'pricing-calculator', href: `${BASE_URL}${PRICING_CALCULATOR_SLUG}/` },
    { label: 'FAQ', id: 'faq' },
    { label: 'Help', id: 'help', href: `${BASE_URL}${HELP_SLUG}/` },
  ],
} as const

/** True only when every `site.legal` field is filled in. */
export const legalReady = [
  legal.entityName,
  legal.registeredAddress,
  legal.grievanceOfficer.name,
  legal.grievanceOfficer.email,
  legal.effectiveDate,
  legal.jurisdictionCity,
].every((value) => value.trim().length > 0)

/** `tel:` link for a displayed phone number ("+91 98765 43210" → "tel:+919876543210"). */
export function telHref(phone: string) {
  return `tel:${phone.replace(/[^\d+]/g, '')}`
}

/** WhatsApp click-to-chat link for a phone number with country code (wa.me takes digits only). */
export function whatsappHref(phone: string) {
  return `https://wa.me/${phone.replace(/\D/g, '')}`
}

/** The current path; the build-time prerender (no `window`) renders the landing page. */
function currentPathname() {
  return typeof window === 'undefined' ? BASE_URL : window.location.pathname
}

/** True when `pathname` is the landing page (the deploy base root). */
/** The standalone WhatsApp API pricing calculator page, prerendered like the landing page. */
export function isPricingCalculatorPath(pathname: string = currentPathname()) {
  const page = `${BASE_URL}${PRICING_CALCULATOR_SLUG}`
  return pathname === page || pathname === `${page}/` || pathname === `${page}/index.html`
}

/** The WhatsApp Business API setup checklist page, prerendered like the landing page. */
export function isSetupChecklistPath(pathname: string = currentPathname()) {
  const page = `${BASE_URL}${SETUP_CHECKLIST_SLUG}`
  return pathname === page || pathname === `${page}/` || pathname === `${page}/index.html`
}

/** Any help centre path: the home page `/help/` and every `/help/<guide>/`, known or not. */
export function isHelpPath(pathname: string = currentPathname()) {
  const page = `${BASE_URL}${HELP_SLUG}`
  return pathname === page || pathname.startsWith(`${page}/`)
}

/** Link to the help centre home, a guide, or a heading in a guide: `helpHref('create-upchatz-account', 'confirm-email')`. */
export function helpHref(slug?: string, hash?: string) {
  return `${BASE_URL}${HELP_SLUG}/${slug ? `${slug}/` : ''}${hash ? `#${hash}` : ''}`
}

/**
 * The full address of a help page on the public site (`https://upchatz.com/help/…`), for the dashboard:
 * it runs on app.upchatz.com, which hosts no public pages, so it links out (in a new tab) to the site's
 * own origin, never to `VITE_APP_URL` or this build's base.
 */
export function helpUrl(slug?: string, hash?: string) {
  return `https://${site.domain}/${HELP_SLUG}/${slug ? `${slug}/` : ''}${hash ? `#${hash}` : ''}`
}

export function isLandingPath(pathname: string = currentPathname()) {
  return pathname === BASE_URL || pathname === BASE_URL.replace(/\/$/, '') || pathname === `${BASE_URL}index.html`
}

/** Link to a landing page section that works both on the landing page and on the other pages. */
export function sectionHref(id: string, pathname: string = currentPathname()) {
  return isLandingPath(pathname) ? `#${id}` : `${BASE_URL}#${id}`
}

/**
 * How Meta's message charges work with UpChatz: one source for the hero, pricing, cost estimate and
 * FAQ. Keep it accurate and hedged: Meta sets and changes its rates and bills them to the business.
 */
export const metaFees = {
  /** Hero highlight. */
  highlight: '0% markup on Meta’s message fees',
  /** Pricing section headline. */
  headline: 'Simple plans. 0% markup on Meta’s fees.',
  /** The promise, in one sentence. */
  promise: `${site.name} adds 0% markup on Meta’s message charges and no extra per-message or wallet fees.`,
  /** Who you pay, and what. */
  howYouPay: `You pay Meta’s own rates, under its current pricing, directly to Meta, plus your ${site.name} plan.`,
  /** Meta's service window rule for India (from 1 October 2026). */
  serviceWindow:
    'Under Meta’s current pricing, replies inside the 24-hour customer service window are free for the first 1,000 per number each month, then charged per message.',
  /**
   * Who bills Meta's charges, and what may happen without a payment method. Hedged like the help
   * centre's "Meta payment method" guide: Meta's pages don't promise a single outcome.
   */
  billedByMeta:
    'Meta bills its charges to your own WhatsApp Business Account. Without a working payment method there, Meta may stop delivering your messages, and under some of Meta’s rules replies too.',
  ratesChange: 'Meta sets these rates and may change them.',
} as const

/**
 * Which phone number can be connected: one source for the landing page, the setup checklist and the
 * help centre. UpChatz doesn’t offer keeping the WhatsApp Business app on the same number
 * (Meta’s shared-number feature), so a number active on WhatsApp is refused by Meta until it is freed. Say so plainly
 * and never promise that the app keeps working on a connected number.
 */
export const numberRule = {
  /** The rule. */
  rule: 'Use a number that is not active on WhatsApp or the WhatsApp Business app.',
  /** What to do when it is. */
  ifActive:
    'If it is, use another number, or back up your chats, delete the WhatsApp account on that number and wait a few minutes.',
  /** Why another number is usually the easier choice. */
  historyLost: 'Deleting the WhatsApp account removes its chat history, and the app stops working on that number.',
} as const

/** The hero's trust line. Text only: no Meta or WhatsApp logos, and no claim that Meta endorses UpChatz. */
export function trustBadgesFor(isMetaTechProvider: boolean): string[] {
  return ['Official WhatsApp Business API', ...(isMetaTechProvider ? ['Meta Tech Provider'] : []), metaFees.highlight]
}

export const trustBadges = trustBadgesFor(site.isMetaTechProvider)

/**
 * Marketing copy per plan. Prices are not here: Razorpay plans are the only source, read from the
 * API (`/api/v1/billing/public-plans/` on the landing page, `/api/v1/billing/plans/` in the dashboard)
 * and matched to this copy by `id`. Contents follow docs/contracts/billing-razorpay.md ("Plan
 * catalogue"); list only features that are built.
 */
export type Plan = {
  id: string
  name: string
  blurb: string
  /** Who the plan is for, shown on every price card as "Best for …". */
  bestFor: string
  limits: string[]
  features: string[]
  recommended?: boolean
}

/**
 * The plan the paid trial gives (the backend's TRIAL_PLAN_SLUG). The trial's price, length and
 * first-month offer are not here: they come from `public-plans.trial`.
 */
export const trialPlanId = 'complete'

export const plans: Plan[] = [
  {
    id: 'marketer',
    name: 'Marketer',
    blurb: 'Campaigns and automations for marketing and lead follow-up.',
    bestFor: 'Coaching, real estate, services and B2B teams sending offers and following up leads',
    limits: ['1 WhatsApp number', '3 team members', 'Unlimited contacts'],
    features: [
      'Campaigns, sent now or scheduled',
      'Keyword automations and opt-in requests',
      'API to send utility and marketing templates from your website',
      'Shared team inbox and templates',
      'CSV contact import with tags',
      'Welcome and away messages, opt-in and opt-out',
      'Analytics reports',
    ],
  },
  {
    id: 'seller',
    name: 'Seller',
    blurb: 'A WhatsApp store for shops, home businesses and service providers.',
    bestFor: 'Shops, restaurants, home bakers, D2C brands, and salons or clinics taking bookings',
    limits: ['1 WhatsApp number', '3 team members', 'Unlimited contacts'],
    features: [
      'Catalog and shop bot with a cart in chat',
      'Cash on delivery, and payment links from your own Razorpay or Cashfree',
      'Orders, and bookings with advance payment',
      'Offer codes and order alerts on your WhatsApp',
      'Chatbot flows: menus, questions and replies built on a canvas',
      'API to send utility templates from your website',
      'Shared team inbox and templates',
      'Welcome and away messages, opt-in and opt-out',
      'Analytics reports',
    ],
  },
  {
    id: 'complete',
    name: 'Complete',
    blurb: 'Seller and Marketer together, for businesses that sell and market on WhatsApp.',
    bestFor: 'Businesses that sell on WhatsApp and also run campaigns to bring buyers back',
    limits: ['2 WhatsApp numbers', '5 team members', 'Unlimited contacts'],
    features: [
      'Everything in Seller',
      'Everything in Marketer',
      'Shared team inbox and templates',
      'Welcome and away messages, opt-in and opt-out',
      'Analytics reports',
    ],
    recommended: true,
  },
]
