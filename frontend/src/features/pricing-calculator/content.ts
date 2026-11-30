// Text of the WhatsApp API pricing calculator page that is also written into its <head> at build
// time (scripts/prerender.mjs, via entry-server.tsx): title, description and the FAQ structured data.
// The FAQ below is rendered on the page too; structured data must match what visitors see.
import { metaFees, PRICING_CALCULATOR_SLUG, site } from '../../config/site'

export const pricingCalculatorPath = `${PRICING_CALCULATOR_SLUG}/`

export const pricingCalculatorMeta = {
  title: `WhatsApp Business API Pricing Calculator for India | ${site.name}`,
  // Under about 155 characters, so search results show it whole.
  description:
    'Free WhatsApp Business API pricing calculator for India. See Meta’s per-message charges for marketing, utility, authentication and service messages.',
}

export type FaqItem = { question: string; answer: string }

export const pricingCalculatorFaq: FaqItem[] = [
  {
    question: 'How much does the WhatsApp Business API cost in India?',
    answer:
      'Two parts: Meta’s charge for each message you send, which depends on the message category, plus whatever your WhatsApp provider charges for its software. Enter your expected messages in the calculator above to see both, using Meta’s current rates for India.',
  },
  {
    question: 'Is the WhatsApp Business API free?',
    answer: `Not entirely. Meta charges per delivered template message (marketing, utility and authentication). ${metaFees.serviceWindow}`,
  },
  {
    question: 'Who bills Meta’s message charges?',
    answer: `${metaFees.billedByMeta} Your provider bills only its own plan.`,
  },
  {
    question: `Does ${site.name} add a markup on Meta’s charges?`,
    answer: `No. ${metaFees.promise} ${metaFees.howYouPay}`,
  },
  {
    question: 'Which message category will my template be in?',
    answer:
      'You choose a category when you submit a template, and Meta reviews it. Offers and promotions are marketing; order, booking and payment updates are utility; one-time passwords are authentication. Meta may change a template’s category if the content doesn’t match.',
  },
  {
    question: 'Is the calculator’s result exact?',
    answer: `No, it is an estimate before GST. ${metaFees.ratesChange} Your real charges depend on what is delivered, and Meta shows them in WhatsApp Manager.`,
  },
]

/** schema.org data for the page: the free tool, and its FAQ. */
export function pricingCalculatorJsonLd(siteUrl: string) {
  const url = `${siteUrl}${pricingCalculatorPath}`
  return [
    {
      '@context': 'https://schema.org',
      '@type': 'WebApplication',
      name: 'WhatsApp Business API Pricing Calculator',
      url,
      description: pricingCalculatorMeta.description,
      applicationCategory: 'BusinessApplication',
      operatingSystem: 'Any',
      inLanguage: 'en-IN',
      isAccessibleForFree: true,
      offers: { '@type': 'Offer', price: '0', priceCurrency: 'INR' },
      publisher: { '@type': 'Organization', name: site.name, url: siteUrl },
    },
    {
      '@context': 'https://schema.org',
      '@type': 'FAQPage',
      mainEntity: pricingCalculatorFaq.map((item) => ({
        '@type': 'Question',
        name: item.question,
        acceptedAnswer: { '@type': 'Answer', text: item.answer },
      })),
    },
  ]
}
