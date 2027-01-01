# Pricing research and decisions (2026-11-30)

Why UpChatz sells **Seller / Marketer / Complete** at these prices. The plan catalogue (limits, features, slugs) is in `docs/contracts/billing-razorpay.md` → "Plan catalogue". Figures are from vendors' public pricing pages and trade press on 30 Nov 2026, in ₹ per month before GST unless noted. Re-check them before relying on them; vendors change prices often.

## Decision

| | Seller (WhatsApp store) | Marketer (marketing and leads) | Complete (both) |
|---|---|---|---|
| Monthly | ₹1,499 | ₹999 | ₹1,999 |
| Annual (20% off) | ₹14,390 | ₹9,590 | ₹19,190 |
| Numbers / team members | 1 / 3 | 1 / 3 | 2 / 5 |
| Contacts | unlimited | unlimited | unlimited |
| Store: catalog, shop bot, COD, payment links, orders, bookings, offer codes, seller alerts | ✓ | – | ✓ |
| Campaigns (send now and scheduled), keyword automations | – | ✓ | ✓ |
| Inbox, templates, contacts, consent, welcome/away messages, analytics | ✓ | ✓ | ✓ |

- **Trial:** 14 days of Complete, with no card.
- **Bigger teams:** "Talk to sales".
- **Meta's message charges:** at cost, billed by Meta to the business's own account. UpChatz shows them with a cost calculator on the pricing page, a Meta spend report in the dashboard, and a payment-method step in onboarding.

### Why split by goal and not by size
- **The products work independently.** Selling on WhatsApp (store, orders, payments) and marketing (campaigns, automations, leads) are each useful on their own, so customers pay only for the side they use. Each side gets a low entry price.
- **It matches what customers already tell us.** The plans mirror the onboarding goal picker (`Workspace.Goal`: sell / marketing / support).
- **Complete is a natural upgrade.** It costs ₹499 less than Seller + Marketer bought separately (₹2,498).
- **Trade-offs we accept:**
  - A seller who also wants to broadcast offers must move to Complete.
  - More seats or numbers come only through Complete or Enterprise until add-ons exist.

### Why these prices
- **Seller at ₹1,499.** Commerce costs more elsewhere:
  - AiSensy sells its chatbot/catalog as a ₹2,500 add-on on top of ₹1,500.
  - Interakt starts commerce at Growth, ₹2,799.
  - DoubleTick puts its chatbot on the ₹7,700 plan.
  - Zoko takes 3% of order value.
- **Marketer at ₹999.** Below AiSensy Basic (about ₹1,500), WATI (₹2,699) and Interakt (₹2,799). It offsets the separate Meta bill and is an easy first purchase.
- **Annual at 20% off.** Inside the market's 10–25% range, and matches Interakt.
  - Complete annual (₹19,190) is above the RBI ₹15,000 limit for recurring debits without extra authentication, so auto-pay renewals need the customer's approval. Pay once is unaffected.
  - If GST (18%) is ever added, Seller annual also crosses ₹15,000.

## Meta's pricing in India (what customers pay Meta)
- **Rates per message, before 18% GST:**
  - marketing ₹0.8631 (up from ₹0.7846 on 1 Jan 2026);
  - utility and authentication ₹0.115.

  These come from trade press; check Meta's own rate card before launch. The values used by the app are `WHATSAPP_RATE_CARD_INR` in `backend/config/settings/base.py`.
- **From 1 Oct 2026:**
  - service replies inside the 24-hour window are free for the first **1,000 per phone number per month**, then about ₹0.115 each;
  - utility messages inside the window are charged;
  - without a valid payment method, Meta stops delivering messages, replies included (error 131042).
- **Messaging limits** are shared across the business portfolio: 250 → 2,000 → 10K → 100K → unlimited.
- **INR billing:** eligible Indian WhatsApp Business Accounts must move to INR billing by **31 Dec 2026**, or delivery stops from 1 Jan 2027.
- **Free entry point:** conversations started from click-to-WhatsApp ads are free inside that window.

**Competitors don't include Meta charges in their plans either.** They resell them from a prepaid wallet with a markup:
- AiSensy charges about ₹1.09 per marketing message;
- Interakt charges ₹0.95–0.97, falling on higher plans.

Both give at most ₹50–200 of trial credit. Paying Meta directly is therefore cheaper for UpChatz customers. The costs are one extra setup step and a bill they may not expect, which the new tools address.

## Market and target customers
- **Market size:**
  - about 535–557 million WhatsApp users in India;
  - about 9.2 crore registered MSMEs (Udyam, Jul 2026).
  Forecasts for the API market disagree, and none covers WhatsApp alone.
- **Who we're for:**
  - Seller: small shops, restaurants, home bakers, D2C sellers, and salons and clinics taking bookings.
  - Marketer: coaching, real estate, services, B2B, and brands running offers.
- **What they'll pay:** there's no hard data on willingness to pay. Common price bands are ₹999, ₹2,499–2,999 and ₹3,499–3,999 a month, and buyers are very price-sensitive. Expect complaints about Meta charges now that replies are no longer free.
- **The free alternative is the WhatsApp Business app.** It offers:
  - a free catalog, labels, quick replies and pay-by-QR;
  - coexistence with the API;
  - Business AI (India, May 2026, free for now);
  - broadcasts capped at 256 contacts who saved the number;
  - Meta One badge plans from ₹639.

  So the API has to earn its price with bulk campaigns, a team inbox, automation and real checkout.

## Competitors
| Vendor | Entry | Mid | Top | Meta charges | Commerce |
|---|---|---|---|---|---|
| AiSensy | Free; Basic ~₹1,500* | Pro ~₹3,200* | ~₹9,100* | Wallet, ~26% markup (₹1.09 marketing) | Chatbot/catalog is a ₹2,500 add-on |
| Interakt | Starter ~₹1,166 (quarterly)* | Growth ₹2,799 | Advanced ₹3,799 | Markup ~10–30%, lower on higher plans | Catalog, checkout bot, orders from Growth |
| WATI | Growth ₹2,699 (3 users) | Pro ₹5,799 | Business ₹16,799 | Per message, markup not stated | Shopify add-on |
| Gallabox | Basic ₹2,399–2,999 (3 users) | ₹5,599–6,999 | ₹13,599–16,999 | Markup, amount not stated | Shopify, Razorpay, Cashfree, catalog on all plans |
| DoubleTick | ₹3,000 (5 agents, 1 number) | Pro ₹7,700 | — | Not shown | Catalog on all plans; chatbot only on Pro |
| Zoko | US$49.99 | $79.99 | $139.99 | At cost plus a flat fee per conversation | 3% of order value after 100 orders |
| BotSpace | Free; Pro from ₹999 (500 contacts) | Priced by contacts | — | At cost, wallet | Catalog on all plans |

\* third-party figure, not on the vendor's own page.

**Patterns:**
- Entry plans cost ₹1,500–3,000, mid plans ₹3,200–7,700, and the top published plans ₹13.6k–16.8k.
- **What drives upgrades:**
  - seats: 3–5 included, ₹500–2,200 per extra seat;
  - chatbots or flows;
  - API access;
  - CRM integrations;
  - extra numbers at ₹1,200–2,499 each;
  - analytics;
  - auto-assignment.
- Most competitors mark up Meta's charges; passing them on at cost is used as a selling point.
- Trials usually last 7 days. Quarterly billing is common.

## Later options (not decided)
- Seat and number add-ons, or a Pro plan above Complete, once custom roles, the audit log, flows or more of the developer API (webhooks) are built.
- A prepaid message wallet (UpChatz billing Meta charges itself). This needs a Meta Solution Partner credit line.
- A higher Seller plan based on order volume.
