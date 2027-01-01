# Feature inventory for pricing

Every feature UpChatz has today and the plan it is on. Status as of 2026-10-22, checked against the code; the **Plan** column was filled on 2026-11-30 from the plan catalogue in `docs/contracts/billing-razorpay.md` ("Plan catalogue: Seller / Marketer / Complete").

This is the source list for deciding tiers. For how features work, see [features.md](features.md). For the API, see `docs/contracts/`.

**Status**

| Label | Meaning |
|---|---|
| **Built** | In the backend and on a dashboard screen |
| **Partly built** | Backend only, or some of it is missing |
| **Not built** | Claimed on the site or planned, no code |

**Gate today** is what the code checks now:
- a feature key (`has_feature`);
- a quota (`check_quota`);
- or *none*, meaning every plan gets it.

**Plan** is the plan (or plans) that include the feature: Seller, Marketer, Complete, or *All plans*. Where *Gate today* doesn't match it yet, the code still has to catch up.

---

## 1. Plans today

From `backend/apps/billing/plans.py` and `entitlements.py` (decided 2026-11-30, `docs/contracts/billing-razorpay.md`). Prices come only from Razorpay plans.

| | Seller | Marketer | Complete |
|---|---|---|---|
| WhatsApp numbers (`whatsapp_numbers`) | 1 | 1 | 2 |
| Team members incl. pending invites (`members`) | 3 | 3 | 5 |
| Contacts (`contacts`) | unlimited | unlimited | unlimited |
| `commerce` | yes | – | yes |
| `campaigns` | – | yes | yes |
| `scheduled_campaigns` | – | yes | yes |
| `keyword_automations` | – | yes | yes |
| `analytics` | yes | yes | yes |
| `api_access` | – | – | – (checked nowhere: every plan has the developer API) |
| Developer API (`docs/contracts/developer-api.md`) | utility templates | utility and marketing templates | utility and marketing templates |

- **Trial:** 14 days on Complete (`TRIAL_PLAN_SLUG`, `TRIAL_DAYS`).
- **Every plan:** the inbox, templates, contacts, CSV import, consent, welcome/away rules and number health are not gated.
- **Developer API (built 1 January 2027, not released yet):** every plan, the trial included, gets API keys (owners and admins, on the API page under Workspace). `POST /api/v1/developer/messages/` sends one approved template to one person from the business's own server. UTILITY templates on every plan; MARKETING templates need `campaigns` (so not Seller) and `marketing_permission: true`; AUTHENTICATION templates are refused. Sending stops with the plan (`trial_required`, `plan_ended`). Legacy Starter, Growth and Pro have `campaigns`, so they may send both, within their contact limits. Not in v1: campaigns, chat replies, outbound webhooks, several recipients per request, reading contacts or messages.
- **Legacy plans:** Starter, Growth and Pro stay in the table, inactive (billing migration 0008). They are hidden from the plans list and checkout; existing subscriptions keep them until the business changes plan.
- **When a subscription is halted, cancelled or expired:** every feature is off, and each limit is frozen at current usage. Nothing is deleted, but nothing new can be added.
- **Only these exist:** three quota metrics and six feature keys. Anything else is not metered (see section 5).

---

## 2. Feature inventory by area

### 2.1 Account, workspace and team

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Sign-up and login | Email and password; access token in memory, refresh token in an HttpOnly cookie | Built | none | All plans |
| Email verification | Link by email; dashboard banner until verified. With `EMAIL_VERIFICATION_REQUIRED_FROM` set (off by default), newer accounts must confirm before connecting a number, sending a campaign or inviting people | Built | none | All plans |
| Password change and reset | Reset by email signs out every session | Built | none | All plans |
| Workspaces | Several businesses per login; name, time zone, business goals | Built | none | All plans |
| Fixed roles | Owner, admin, agent, viewer (`common/roles.py`) | Built | none | All plans |
| Team invitations | Invite by email with a role, resend, revoke, change role | Built | `members` | All plans (3 members on Seller and Marketer, 5 on Complete) |
| Onboarding | Goal picker, guided tour, setup checklist ordered by goal | Built | none | All plans |

### 2.2 WhatsApp connection

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Embedded Signup | Connect a number in a few clicks the official way | Built | `whatsapp_numbers` | All plans (1 number on Seller and Marketer, 2 on Complete) |
| Coexistence | Keep using the WhatsApp Business app on the same number | Backend only, not offered yet | `whatsapp_numbers` | All plans |
| Several numbers / accounts | More than one WABA and number per workspace, default number | Built | `whatsapp_numbers` | Complete (2 numbers); Seller and Marketer have 1 |
| Number health | Quality rating, messaging-limit tier, display-name status, nightly refresh | Built | none | All plans |
| Safety auto-pause | Campaigns pause on quality drop, template change, a number or account restriction, a registration problem or maintenance reported by Meta | Built | none | Marketer, Complete (it pauses campaigns) |

### 2.3 Message templates

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Template builder | Marketing, utility, authentication; text/image/video/document/location header (the review sample is uploaded from the builder); quick reply, URL, phone, copy-code, OTP buttons; live preview | Built | none | All plans |
| Submit, sync, duplicate | Submit to Meta, hourly sync, rejection reasons, duplicate, delete on Meta | Built | none | All plans |
| Template quality | Meta's quality score and status shown | Built | none | All plans |

### 2.4 Contacts and consent

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Contacts | Add, edit, search, delete, custom attributes; a customer who writes in is always saved and counts towards the limit | Built | `contacts` (manual create and import only) | All plans (unlimited contacts) |
| Tags | Coloured tags, bulk add/remove | Built | none | All plans |
| CSV import | Column mapping, dedupe by phone, tag on import, opt-in with source, failed-rows download | Built | `contacts` (rows over limit skipped) | All plans |
| Opt-in / opt-out | Record consent with evidence, full consent history | Built | none | All plans |
| Consent keywords | Per-workspace opt-in and opt-out words; STOP, UNSUBSCRIBE, STOP PROMOTIONS and STOP ALL always apply | Built | none | All plans |
| Opt-in button | Automation action that asks for opt-in with Yes/No buttons | Built | none | Marketer, Complete |

### 2.5 Team inbox

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Shared inbox | Open, Mine, Unassigned, Closed views; filter by number, unread, search | Built | none | All plans |
| Assignment | Assign to me or a teammate | Built | none | All plans |
| Internal notes | Notes on a conversation, not sent to the customer | Built | none | All plans |
| Media | Send and receive images, video, audio, documents; receive location, contacts, reactions, stickers | Built | none | All plans |
| 24-hour window | Free text inside the window, template outside it | Built | none | All plans |
| Start a conversation | New conversation from a contact | Built | none | All plans |
| Read receipts and live updates | Blue ticks to the customer; realtime socket in the dashboard | Built | none | All plans |

### 2.6 Campaigns

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Broadcast | One approved template to tags (any/all) or picked contacts, from one chosen number | Built | none | Marketer, Complete |
| Personalisation | Variables from contact field, attribute or fixed text, with fallback; media header from an uploaded file | Built | none | Marketer, Complete |
| Consent rules | Opted-out skipped; marketing needs opt-in; per-user marketing limit handled | Built | none | Marketer, Complete |
| Cost estimate | Estimated Meta charge in INR before sending | Built | none | Marketer, Complete |
| Send now | Launch immediately | Built | none | Marketer, Complete |
| Schedule | One date and time | Built | `scheduled_campaigns` (checked when scheduling and again when due) | Marketer, Complete |
| Pause, resume, cancel | Control a running campaign | Built | none | Marketer, Complete |
| Report | Delivery funnel (sent, delivered, read, replied, failed), recipients table, live progress | Built | none | Marketer, Complete |
| Pacing | Batched sends within Meta's throughput | Built | none | Marketer, Complete |

### 2.7 Automations

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Welcome / first message rule | Trigger on first inbound message or new contact | Built | none | All plans |
| Away message | Trigger outside business hours; weekly business-hours editor | Built | none | All plans |
| Keyword rules | Exact or contains match | Built | `keyword_automations` (on activate and at run time) | Marketer, Complete |
| Actions | Up to 5 per rule: send text, send template, add tags, assign, close, send shop menu, send catalog, send collection, ask to opt in | Built | none (commerce actions skip without a store) | All plans; shop, catalog and collection actions need Seller or Complete; ask to opt in needs Marketer or Complete |
| Rule options | Priority, stop processing, cooldown, limit to one number; max 10 automated sends per conversation per hour | Built | none | All plans |
| Run log | History of every run with outcome | Built | none | All plans |

### 2.8 Analytics

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Overview | KPI cards compared with the previous period | Built | `analytics` | All plans |
| Reports | Messages, templates, campaigns, team (per member) | Built | `analytics` | All plans |
| Commerce report | Orders, revenue, top products | Built | `analytics` + `commerce` | Seller, Complete |
| CSV export | Each report as CSV | Built | `analytics` | All plans |
| Date range | Up to 92 days | Built | `analytics` | All plans |

### 2.9 Sell on WhatsApp

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Catalog: products | Price, sale price, SKU, images, stock, max per order, availability | Built | `commerce` (writes) | Seller, Complete |
| Catalog: services | Duration, bookings, advance or full payment | Built | `commerce` (writes) | Seller, Complete |
| Collections | Group and order products | Built | `commerce` (writes) | Seller, Complete |
| Catalog CSV import | Upsert by SKU, up to 5,000 rows | Built | `commerce` (writes) | Seller, Complete |
| Meta native catalog | Connect or create a Meta catalog, sync products, cart and catalog switches per number (needs Meta App Review) | Built | `commerce` (writes) | Seller, Complete |
| Shop bot | Menu → collections → product cards → cart in chat, "My orders", talk to a human | Built | `commerce` | Seller, Complete |
| Native WhatsApp cart | Accepts carts from Meta catalog | Built | `commerce` | Seller, Complete |
| Store settings | Store on/off, shop mode, welcome menu, store link | Built | `commerce` (to turn on) | Seller, Complete |
| Delivery checkout | Saved/WhatsApp/typed address, 6-digit pincode, serviceable-pincode list, min order, shipping fee, free shipping above | Built | `commerce` | Seller, Complete |
| Cash on delivery | On/off, COD fee, COD order cap, mark collected | Built | `commerce` | Seller, Complete |
| Online payments | Seller's own Razorpay or Cashfree; payment links; confirmed by return page and polling, optional webhook | Built | `commerce` | Seller, Complete |
| Orders | List, filters, timeline, notes; confirm, packed, shipped (courier/AWB), delivered, cancel, refund mark | Built | `commerce` | Seller, Complete |
| Buyer notifications | Order and booking updates, session message or template outside the window; starter templates; one payment reminder per unpaid link, with a default template outside the window | Built | `commerce` | Seller, Complete |
| Bookings | Day and time window, reminders (hours before + evening before), confirm/reschedule/cancel buttons, no-show, completed | Built | `commerce` | Seller, Complete |
| Booking payments | Advance or full online payment, pay at shop, balance paid later | Built | `commerce` | Seller, Complete |
| Offer codes | Percent (with cap) or amount, on all/products/services/items, min order, dates, total and per-customer limits | Built | `commerce` (writes) | Seller, Complete |
| Counter redemption | Redeem a code by phone at the shop | Built | `commerce`, `contacts` | Seller, Complete |
| Ad attribution | Click-to-WhatsApp ad source saved on offer claims | Built (data only, no report) | `commerce` | Seller, Complete |
| Seller alerts | New order/booking, needs attention, cancelled, to up to 3 personal numbers from UpChatz's number; accept, pack, ship, cancel buttons; ORDERS and HELP commands | Built (needs the platform alerts number set up) | none | Seller, Complete |
| Stock reservation | Held at checkout, released on cancel or expiry | Built | `commerce` | Seller, Complete |

### 2.10 UpChatz's own billing

| Feature | What it does | Status | Gate today | Plan |
|---|---|---|---|---|
| Plans and checkout | Monthly or annual; auto-pay subscription or pay once (Razorpay) | Built | n/a | All plans |
| Usage meters | Numbers, members, contacts against the plan | Built | n/a | All plans |
| GST invoices | Invoice numbering per financial year, PDF download, billing profile with GSTIN | Built | n/a | All plans |
| Renewal reminders | Email before a prepaid period ends | Built | n/a | All plans |

### 2.11 Support and services (not software)

What the plan cards promise today (`frontend/src/config/site.ts`).

| Promise | Where | Plan |
|---|---|---|
| Email support | Starter | Not set by the new catalogue (was the Starter card) |
| Chat and email support | Growth | Not set by the new catalogue (was the Growth card) |
| Onboarding call and verification help | Pro | Not set by the new catalogue (was the Pro card) |
| Priority phone support | Pro | Not set by the new catalogue (was the Pro card) |
| Custom limits, dedicated onboarding, SLA, invoicing on purchase order, Meta verification help | Enterprise strip on the pricing section | Talk to sales (limits raised per workspace in admin) |
| Setup help included | Final call to action on the landing page | All plans |

---

## 3. Meta's message charges

- **How Meta bills:** Meta bills each seller's own WhatsApp Business Account directly, and UpChatz adds no markup (UpChatz is a Tech Provider).
- **What UpChatz shows:** an estimate only, in the campaign wizard, using `WHATSAPP_RATE_CARD_INR` in `config/settings/base.py`.
- **Nothing else:** there is no wallet, credit top-up or re-billing.

---

## 4. Sold but not built

These are claims on the site or the plan cards with no matching feature.

| Claim | Where it's claimed | What exists |
|---|---|---|
| Webhooks, test keys and the wider REST API | `landing/sections/Developers.tsx`, `Faq.tsx` | The developer API (v1) sends one approved template per request with live keys; no webhooks, no test keys, no reading of contacts or messages |
| Recurring campaigns (daily, weekly, monthly) | Growth card, `Features.tsx` | One-time schedule only |
| Quiet hours; pause or edit an upcoming run | `Features.tsx` | A scheduled campaign can only be cancelled |
| Advanced automation flows | Pro card | Single-step rules with up to 5 actions; no flow builder |
| Custom roles and per-number access | Pro card, `Features.tsx`, `Security.tsx` | Four fixed roles; agents see every number |
| Audit log | Pro card | Consent history only |
| Saved replies | `Features.tsx` (Inbox) | None |
| Auto-distribute conversations | `Features.tsx` (Inbox) | Manual assignment, or the `assign` automation action |
| Contact lists | `Features.tsx` (Contacts) | Tags only |
| Export contacts and message history | `Features.tsx`, `Security.tsx` | Analytics CSV only |
| Meta charges per campaign and per month | `Features.tsx` (Analytics) | Estimate before sending only |
| Number migration from another provider | `GettingConnected.tsx` | Guidance only, no screen |

**Also:** until 2026-11-30 Sell on WhatsApp was on every plan (`commerce`) and no plan card mentioned it; it is now the Seller plan and part of Complete.

---

## 5. Levers for tiering (not metered today)

These could become a plan limit or gate, but the code doesn't count or check them now. This section lists facts only; nothing here is a decision.

| Possible lever | Today |
|---|---|
| Products / services in the catalog | Unlimited |
| Automation rules | Unlimited (5 actions per rule) |
| Campaigns or recipients per month | Unlimited (Meta's tier is the only cap) |
| Orders or bookings per month | Unlimited |
| Seller-alert numbers | Fixed at 3 for everyone |
| Meta native catalog mode vs bot only | Both on every plan with `commerce` |
| Bookings and booking payments | Same gate as products (`commerce`) |
| Offer codes | Same gate as products (`commerce`) |
| Online payments vs COD only | Both on every plan with `commerce` |
| Analytics range / export | 92 days and CSV for everyone with `analytics` |
| Welcome and away rules vs keyword rules | Welcome/away on every plan; keyword gated |
| Extra numbers or members as paid add-ons | Not possible; only plan limits |

---

## 6. Gaps found while listing (resolved 2026-10-22)

- **Plans page showed raw keys.** The dashboard Plans page now names each feature ("Scheduled campaigns", "Sell on WhatsApp"); unknown keys are shown as words (`frontend/src/features/dashboard/billing/plans.ts` `featureLabel`). The mock returns the backend's keys, so tests cover it. `api_access` stays hidden: nothing checks it (the developer API is on every plan by its features).
- **Contacts from chats.** Every contact counts towards the `contacts` limit, including ones created when a customer writes in. Those inbound contacts are never blocked, so a customer's message is never dropped; reaching the limit then blocks manual adds and imports. The inbox only starts conversations with existing contacts, so nothing business-initiated creates contacts past the limit.
- **Schedules are re-checked.** When a scheduled campaign is due and the plan no longer has `scheduled_campaigns`, it is paused with the reason and sends nothing; *Resume* sends it now. Resuming into a future time needs the feature.
- **Payment reminder is sent.** `orders.send_payment_reminders` (every 5 minutes) reminds the buyer once per checkout attempt, 15 minutes after the link was sent (`ORDER_PAYMENT_REMINDER_MINUTES`, 0 = off), while the link has more than 5 minutes left.
- **Contract updated.** `docs/contracts/wave-2.md` lists all five feature keys.
- **Old doc updated.** `docs/product/features.md` covers analytics, offers, bookings and booking payments, onboarding, and prices from Razorpay.
