// Text of the WhatsApp Business API setup checklist page. Its title, description and FAQ structured
// data are also written into the page's <head> at build time (scripts/prerender.mjs, via
// entry-server.tsx); structured data must match what visitors see.
// Keep Meta's rules accurate and hedged: Meta sets the limits, reviews and charges, and changes them.
import { metaFees, numberRule, SETUP_CHECKLIST_SLUG, site } from '../../config/site'

export const setupChecklistPath = `${SETUP_CHECKLIST_SLUG}/`

export const setupChecklistMeta = {
  title: `WhatsApp Business API Setup Checklist for India | ${site.name}`,
  // Under about 155 characters, so search results show it whole.
  description:
    'Everything you need before your first WhatsApp Business API message: Meta account, phone number, display name, payment method, opt-ins and verification.',
}

export type ChecklistItem = {
  id: string
  title: string
  detail: string
  /** The help centre guide with the full steps (its slug), when there is one. */
  guide?: string
}

export type ChecklistSection = {
  id: string
  title: string
  /** Who the section is for: shown next to its title. */
  badge: string
  intro?: string
  items: ChecklistItem[]
}

export const checklistSections: ChecklistSection[] = [
  {
    id: 'connect',
    title: 'Connect your WhatsApp number',
    badge: 'Required',
    intro: `You do this inside ${site.name}: Meta’s signup window opens from WhatsApp → Connect number and guides you through it.`,
    items: [
      {
        id: 'facebook-account',
        title: 'A Facebook account',
        detail:
          'You log in with it during Meta’s signup. A personal account is fine: it is only used to manage your business assets.',
        guide: 'facebook-account',
      },
      {
        id: 'business-portfolio',
        title: 'A Meta Business portfolio',
        detail: 'Formerly called Business Manager. If you don’t have one yet, you can create it during signup.',
        guide: 'meta-business-portfolio',
      },
      {
        id: 'whatsapp-business-account',
        title: 'A WhatsApp Business Account',
        detail: 'Created for you during signup, inside your business portfolio.',
        guide: 'connect-whatsapp-number',
      },
      {
        id: 'phone-number',
        title: 'A phone number',
        detail:
          `Mobile, landline or toll-free, able to receive a one-time code by SMS or voice call. ${numberRule.rule} ${numberRule.ifActive}`,
        guide: 'choose-phone-number',
      },
      {
        id: 'display-name',
        title: 'A display name',
        detail:
          'The business name customers see in WhatsApp. It must match or clearly relate to your business or brand, and Meta reviews it.',
        guide: 'whatsapp-display-name',
      },
      {
        id: 'payment-method',
        title: 'A payment method in WhatsApp Manager',
        detail: `Add it at Meta, in WhatsApp Manager or Business Suite’s Billing & payments, once your number is connected (or when Meta asks while you connect it). Don’t add money anywhere else first. ${metaFees.billedByMeta}`,
        guide: 'meta-payment-method',
      },
    ],
  },
  {
    id: 'contacts',
    title: 'Prepare your contacts',
    badge: 'Required',
    items: [
      {
        id: 'customer-list',
        title: 'Your customer list',
        detail: 'Names and phone numbers with country code, as a CSV file, ready to import into Contacts.',
      },
      {
        id: 'opt-in',
        title: 'Opt-in for marketing messages',
        detail: `Send marketing messages only to people who agreed to hear from you: a checkbox at checkout, a signup form, or a customer who messaged you first. ${site.name} records opt-ins and handles STOP replies.`,
      },
      {
        id: 'whatsapp-rules',
        title: 'WhatsApp’s rules',
        detail:
          'Read the WhatsApp Business Policy and Meta’s Commerce Policy: no spam, and no products or services WhatsApp doesn’t allow.',
      },
    ],
  },
  {
    id: 'grow',
    title: 'Grow your sending limits',
    badge: 'Recommended',
    intro: 'Not needed to start: you can connect and send right away. These unlock higher limits as you grow.',
    items: [
      {
        id: 'business-verification',
        title: 'Meta business verification',
        detail:
          'Done in Meta Business Settings. Without it, Meta currently limits business-initiated messages to 250 unique customers per 24 hours. Verification, or enough good-quality messages, can raise that to 2,000 under Meta’s current rules. Keep ready a document in your business name (GST certificate, Udyam registration or incorporation certificate), a website with the same business name, and a business email on that website’s domain.',
        guide: 'meta-business-verification',
      },
      {
        id: 'templates',
        title: 'Your first message templates',
        detail: `Write them in ${site.name} → Templates. Meta approves each template before you can use it to start a conversation, or to message someone more than 24 hours after they last wrote to you.`,
        guide: 'first-message',
      },
      {
        id: 'verified-badge',
        title: 'Verified badge (optional)',
        detail:
          'Once your business is verified you can apply for Meta’s verified badge. It is a separate Meta product, paid to Meta.',
        guide: 'meta-business-verification',
      },
    ],
  },
  {
    id: 'selling',
    title: 'Selling on WhatsApp',
    badge: 'Seller and Complete plans',
    items: [
      {
        id: 'payment-gateway',
        title: 'Your own Razorpay or Cashfree account',
        detail: `With KYC completed. Buyers pay you directly into your own account; ${site.name} never holds your money. Cash on delivery works without a gateway.`,
      },
      {
        id: 'products',
        title: 'Your products or services',
        detail:
          'Photos, names, prices and stock. For services, decide whether buyers pay an advance or the full amount when they book.',
      },
      {
        id: 'delivery',
        title: 'Your delivery details',
        detail: `The pincodes you deliver to, your shipping fee and your courier. ${site.name} doesn’t ship orders.`,
      },
      {
        id: 'native-catalog',
        title: 'Native WhatsApp catalog (optional)',
        detail: `Needs Meta Commerce Manager and Meta’s review of each product. Without it, buyers still browse and order through ${site.name}’s menus and cart.`,
      },
    ],
  },
  {
    id: 'account',
    title: `Your ${site.name} account`,
    badge: 'Required',
    items: [
      {
        id: 'business-email',
        title: 'A business email',
        detail: `For your ${site.name} login. Confirm it from the email we send you.`,
        guide: 'create-upchatz-account',
      },
      {
        id: 'website',
        title: 'Your website or privacy policy link',
        detail: 'Shown on your WhatsApp business profile. Meta also asks for it during business verification.',
        guide: 'meta-business-details',
      },
      {
        id: 'team',
        title: 'Your team’s email addresses',
        detail: 'If staff will reply to customers from the shared inbox, invite them from Team.',
      },
      {
        id: 'migration',
        title: 'Moving from another provider? (optional)',
        detail: `Your old provider must release or disconnect the number first. Write to us before you start, with the number and the provider’s name.`,
        guide: 'number-already-on-whatsapp',
      },
    ],
  },
]

export const checklistItemCount = checklistSections.reduce((total, section) => total + section.items.length, 0)

export type FaqItem = { question: string; answer: string }

export const setupChecklistFaq: FaqItem[] = [
  {
    question: 'What do I need to start using the WhatsApp Business API?',
    answer:
      'A Facebook account, a Meta Business portfolio, a phone number that can receive a verification code, a display name that matches your business, and a payment method in WhatsApp Manager. Your WhatsApp Business Account is created during signup.',
  },
  {
    question: 'Do I need a GST certificate for the WhatsApp Business API?',
    answer:
      'Not to start: you can connect a number and send messages without business verification, within Meta’s starter limit. To raise your limits, Meta’s business verification asks for a document in your business name, such as a GST certificate, Udyam registration or incorporation certificate.',
  },
  {
    question: 'Can I keep the WhatsApp Business app on the number I connect?',
    answer: `No, not today: a number connected to ${site.name} can’t stay on the WhatsApp Business app. Keep the app on your current number and use another number for ${site.name}, or free your current number: back up your chats, delete the WhatsApp account on it and wait a few minutes. ${numberRule.historyLost}`,
  },
  {
    question: 'How long does setup take?',
    answer:
      'Most businesses connect their number in one sitting. Meta’s reviews of display names, templates and business verification can take longer, so start verification early.',
  },
]

/** schema.org data for the page: the checklist page itself, and its FAQ. */
export function setupChecklistJsonLd(siteUrl: string) {
  const url = `${siteUrl}${setupChecklistPath}`
  return [
    {
      '@context': 'https://schema.org',
      '@type': 'WebPage',
      name: 'WhatsApp Business API setup checklist',
      url,
      description: setupChecklistMeta.description,
      inLanguage: 'en-IN',
      publisher: { '@type': 'Organization', name: site.name, url: siteUrl },
    },
    {
      '@context': 'https://schema.org',
      '@type': 'FAQPage',
      mainEntity: setupChecklistFaq.map((item) => ({
        '@type': 'Question',
        name: item.question,
        acceptedAnswer: { '@type': 'Answer', text: item.answer },
      })),
    },
  ]
}
