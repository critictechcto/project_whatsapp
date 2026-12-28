# Paid trial (₹99 for 14 days), half-price first month, auto-pay

Decided by the owner on 23 Dec 2026. This replaces the free trial for **new** workspaces. It builds on
[billing-razorpay.md](billing-razorpay.md) (prices come only from Razorpay plans) and
[billing-promo-codes.md](billing-promo-codes.md) (promo codes are switched off for customers, see below).
Conventions from `docs/contracts/wave-2.md` apply (error envelope, roles, `X-Workspace-ID`).

Amounts below (₹99, 14 days, 50%, 7 days) are the **defaults** of an admin setting. Code and copy never
hard-code them: the backend reads the setting (and snapshots it per purchase), the frontend reads every
amount from the API.

## Product rules

1. **Trial purchase.** A one-time payment (default ₹99, before GST; GST follows `BILLING_GST_ENABLED` like
   every plan) buys the trial plan (`TRIAL_PLAN_SLUG`, Complete) for N days (default 14). The days start
   when the payment is confirmed. No mandate, no automatic charge afterwards.
2. **First-month offer.** A workspace that bought the trial automatically gets P% off (default 50) its
   first **monthly** period of any active plan. No code. Available from the trial purchase until
   `trial_ends_at + G days` (default 7). Once per business (see "Once per business").
3. **Offer checkout = auto-pay.** The discounted first month is paid at the moment the customer approves
   the auto-pay mandate, on the same screen. Month 2 onwards: the full plan price by auto-pay. The offer
   is granted only when Razorpay reports the mandate as approved (`authenticated`/`active`).
4. **No "pay once" for plans.** New plan checkouts are auto-pay only (monthly or annual). Annual is auto-pay
   at the normal price, no offer. The "Auto-pay / Pay once" choice disappears from the UI.
5. **Before paying.** A new workspace starts in status `awaiting_payment`: members can sign in, look around,
   and connect **one** WhatsApp number. Nothing can be sent and the store is off until the trial (or a
   plan) is paid.
6. **Existing customers.** Existing `trialing` (free) rows run to their `trial_ends_at`. Existing paid,
   prepaid and auto-pay subscriptions keep working until their period ends. None of them get the offer
   (no `TrialPurchase`). A prepaid customer renews by auto-pay (pay once is gone).
7. **Promo codes.** Hidden from customers and refused server-side. Code, tables and admin history stay.

## Data model (`apps.billing`)

### `TrialSettings` (singleton, pk = 1; Django admin "Billing → Trial settings")
| Field | Default | Limits (validators + DB check) |
|---|---|---|
| `trial_price_paise` (before GST) | 9900 | 100 – 99_900 |
| `trial_days` | 14 | 1 – 30 |
| `first_month_discount_percent` | 50 | 1 – 90 |
| `offer_days_after_trial` | 7 | 0 – 30 |
| `trial_on_sale` (bool) | true | when false, no new trial purchases (existing ones unaffected) |

`trial_settings()` returns the row, creating it with the defaults. Owner-friendly labels and help texts like
the promo admin. Edits never change existing purchases (they are snapshotted).

### `TrialPurchase`
One per workspace that paid for the trial. Snapshot of what was promised.
- `workspace` OneToOne `tenants.Workspace`, `SET_NULL`, null (kept for the repeat check after deletion);
  `workspace_id_copy` (UUID).
- `owner` FK user `SET_NULL` null, `owner_email` (lower-cased copy).
- `billing_order` OneToOne `BillingOrder` (`PROTECT`).
- Snapshot: `price_paise` (before GST), `amount_paise` (charged), `trial_days`, `discount_percent`,
  `offer_days_after_trial`.
- `trial_started_at`, `trial_ends_at`, `offer_ends_at` (= `trial_ends_at + offer_days_after_trial`).
- `offer_used_at` (null until a discounted first month is confirmed), `offer_checkout` FK (below), null.
- `whatsapp_numbers` (JSON list of E.164 display numbers connected in the workspace at purchase).

### `BillingOrder.kind`
New field `kind`: `plan` (default, existing rows) | `trial`. A trial order has `plan` = trial plan,
`interval` = `monthly` (unused) and `amount_paise` = the snapshot amount.

### `AutopayCheckout`
One row per Razorpay subscription created by a plan checkout (full price or offer). Snapshot of what the
customer saw. Replaces the role of `Subscription.checkout_plan/checkout_interval` for new checkouts (keep
those fields working for rows created before).
- `workspace` FK, `razorpay_subscription_id` (unique), `plan` FK, `interval`.
- `list_price_paise` (before GST), `discount_percent` (null = no offer), `first_charge_paise` (charged at
  approval, GST-inclusive; 0 when Razorpay charges the first cycle itself), `recurring_charge_paise`
  (GST-inclusive, the Razorpay plan amount), `first_period_end` (when the first full charge happens for
  an offer checkout), `mechanism` (`addon` | `offer_id` | `none`), `razorpay_offer_id` (blank unless
  `offer_id`).
- `status`: `created` → `authenticated` (mandate approved, first payment confirmed) | `abandoned` |
  `refunded` (payment captured but the mandate never became valid, see money cases).
- `first_payment_id` (Razorpay `pay_…`, unique, null), `authenticated_at`.
- `trial_purchase` FK null (set for offer checkouts).

### `Subscription.Status.AWAITING_PAYMENT = "awaiting_payment"`
New status. `services.get_subscription` creates **new** subscriptions as `awaiting_payment` on the trial plan
with `trial_ends_at = null` (the `WorkspaceCreated` receiver keeps calling it). Rows that already exist
are not changed by the migration.

## Status semantics (entitlements, `apps.billing.entitlements`)

| Status | Features | Limits | Sending |
|---|---|---|---|
| `awaiting_payment` | none | `whatsapp_numbers` = 1, others = current usage | **blocked** (`trial_required`) |
| `trialing`, `active`, `pending` | plan | plan | allowed |
| `halted`, `cancelled`, `expired` | none | current usage | **blocked** (`plan_ended`), see "When access ends" |

- `entitlements.AWAITING_PAYMENT = "awaiting_payment"`, `entitlements.can_send(workspace) -> bool` (True
  only for `trialing`, `active`, `pending`) and `entitlements.send_block_reason(workspace)` →
  `"trial_required"` | `"plan_ended"` | None. `Entitlements` gains `can_send`, `send_block_reason` and
  `access_ended_at`.
- **Sending gate** in the one sending path `apps.inbox.sending`: `send_message` (before storing the
  message) and `check_dispatch_policy` (before calling Meta, for messages queued earlier) raise
  `TrialRequired(SendPolicyError)`, code `trial_required`, 409, message "Start your trial to send
  messages." Every caller that already handles `SendPolicyError` keeps working; callers in receivers
  (automations, shop, consent replies, flows, seller alerts) must not crash on it.
- Incoming messages are still stored, and STOP opt-outs still recorded (they don't send).
- Seller alerts from the platform number are not workspace sends and are unaffected.
- Once access has ended the same gate raises `PlanEnded(SendPolicyError)`, code `plan_ended`, 409,
  message "Your plan has ended. Choose a plan to reply." (see "When access ends").

## Razorpay mechanism for the discounted first month (behind one interface)

`apps/billing/razorpay.py` gains **one** function the product flow calls:
`create_first_month_offer_subscription(*, plan_id, total_count, notes, list_price_paise, discount_percent,
first_period_end, recurring_charge_paise) -> OfferSubscription` (dataclass: `entity`, `mechanism`,
`first_charge_paise`, `razorpay_offer_id`). `settings.BILLING_OFFER_MECHANISM` picks the implementation:

- `addon` (default until Step 0 says otherwise): `POST /v1/subscriptions` with `start_at =
  first_period_end` and one add-on `{"item": {"name": "First month at P% off", "amount":
  first_charge_paise, "currency": "INR"}}`. Razorpay charges the add-on at approval, the plan amount from
  `start_at`. Step 0 (test mode) showed the authorisation invoice is exactly the add-on amount.
- `offer_id`: `POST /v1/subscriptions` with `offer_id = settings.RAZORPAY_FIRST_MONTH_OFFER_IDS[plan slug]`
  (an Offer made in the Razorpay dashboard: percentage, 1 cycle), immediate start. The function checks
  the amount Razorpay will charge for the first cycle (the subscription's or its invoice's amount)
  equals `first_charge_paise` and refuses (cancels the subscription, raises `OfferMismatch`) otherwise.

The rest of the flow (snapshot, verify, webhooks, invoices) doesn't depend on the mechanism except
where noted. Fake client: `FakeRazorpayClient.create_subscription` accepts `start_at`, `addons`,
`offer_id`; it gains `authenticate_subscription(id, payment_id=…)` (status `authenticated`, a paid
add-on invoice with a captured payment), `fetch_subscription_invoices(id)` and `refund_payment(id,
amount, notes)`.

## Money amounts

- Trial: `amount_paise = checkout_total_paise`-style GST total of `trial_price_paise` (buyer state from
  the billing profile, same as plans).
- Offer: `list = Plan.price_paise("monthly")` (before GST); `discount = list * percent // 100` (same
  rounding as promo codes: reuse their helper); `subtotal = list - discount`; `first_charge_paise =
  GST total of subtotal`. Must be ≥ 100 paise or the offer isn't shown for that plan.
- `first_period_end`: the offer month starts at `max(now, trial_ends_at)` and ends one month later
  (`period_end_after`, 30 days, as elsewhere). So buying during the trial loses no trial days: the
  chosen plan applies at once and the first full charge is one month after the trial would have ended.
- `recurring_charge_paise`: the Razorpay plan amount (GST-inclusive).

## API

All under `/api/v1/billing/`. Owner-only writes, as for checkout today.

### `GET public-plans/` (public) adds `trial`
```
"trial": null | {
  "price_paise": int,          // before GST
  "amount_paise": int,         // charged with GST at the seller's own state (display only)
  "days": int,
  "first_month_discount_percent": int,
  "offer_days_after_trial": int
}
```
`null` when `trial_on_sale` is false.

### `GET subscription/` (`Subscription`) adds
- `status` enum gains `awaiting_payment`.
- `can_send: bool` (False for `awaiting_payment`, `halted`, `cancelled`, `expired`).
- `send_block_reason: "trial_required" | "plan_ended" | null` (`SendBlockReasonEnum`): why nothing can be
  sent; null while sending is allowed.
- `trial_offer: TrialOffer`:
```
{
  "can_buy_trial": bool,            // status awaiting_payment, trial on sale, not used by this business
  "trial_unavailable_reason": null | "already_used" | "not_on_sale" | "not_needed",
  "trial": null | { price_paise, amount_paise, days },          // what buying now costs
  "purchased": bool,
  "trial_ends_at": datetime | null,
  "offer": null | {                 // present while the offer can be used
     "discount_percent": int,
     "ends_at": datetime,
     "first_period_end_if_bought_now": datetime
  },
  "offer_used": bool
}
```
- `next_charge: null | { "at": datetime, "amount_paise": int }` for auto-pay plans (and offer months).
- `payment_mode` stays (`autopay` | `one_time` | null) for existing rows.

### `GET plans/` (`Plan`) adds per plan
`first_month_offer: null | { "discount_percent", "list_price_paise", "subtotal_paise", "first_charge_paise",
"first_period_end", "recurring_charge_paise" }` for the calling workspace (monthly only), null otherwise.

### `POST trial/checkout/` → `CheckoutSession` (order mode)
Owner only, billing profile complete (409 `billing_profile_required`). Refusals: 409 `trial_already_used`,
409 `trial_not_available` (not on sale, or status isn't `awaiting_payment`), 503 `upstream_unavailable`.
Reuses the workspace's open unpaid trial order when Razorpay still says it is unpaid (two tabs, double
clicks); a paid one is fulfilled and 409 `already_paid`.
Session: `provider: "razorpay"`, `payment_mode: "one_time"`, `order_id`, `amount_paise`, `key_id`,
`description` ("UpChatz 14-day trial of the Complete plan", from data).
Verify through the existing `POST checkout/verify/` with `razorpay_order_id` (the order's `kind` decides
what fulfilment does).

### `POST checkout/` (plans)
- `payment_mode` is ignored when absent; `one_time` → 400 `invalid` ("Plans are paid by auto-pay.").
  Cashfree provider: unchanged code path, but not reachable from the UI.
- `promo_code` non-empty → 400 `promo_codes_unavailable`. `POST promo-codes/check/` → same 400.
- Monthly with an available offer → offer checkout (Razorpay subscription via the interface above, an
  `AutopayCheckout` snapshot). Otherwise a full-price auto-pay subscription (existing flow) plus an
  `AutopayCheckout` row with `discount_percent = null`.
- `CheckoutSession` adds `terms`:
```
{ "amount_today_paise": int, "next_charge_at": datetime, "next_charge_paise": int,
  "interval": "monthly"|"annual", "discount_percent": int|null, "cancel_hint": str }
```
  (`amount_today_paise` is what the approval charges: the offer price for an offer checkout, the plan
  amount otherwise.)
- Two tabs / double clicks: an open, unauthenticated `AutopayCheckout` for the same plan, interval and
  amounts is reused (Razorpay still says `created`); otherwise it is replaced and the old Razorpay
  subscription cancelled.

### `POST subscription/cancel/`
- During the offer month (auto-pay authenticated, no full charge yet): Razorpay subscription cancelled
  **immediately** (nothing further is charged); locally `status` stays `active` with
  `cancel_at_period_end = true` until `current_period_end`; then the hourly task sets `cancelled`.
  A `subscription.cancelled` webhook that arrives earlier must not end access early.
- Elsewhere unchanged.

## Flows

### Trial purchase (follows the one-time order flow)
1. `trial/checkout/` → Razorpay order (notes include `kind: trial`) and `BillingOrder(kind=trial)`.
2. Checkout with `order_id`; verify (signature `order_id|payment_id`, order belongs to the workspace,
   fetch order: `paid` with a captured payment) or webhook `order.paid` (amount must equal the order's).
3. `fulfil_order` for `kind=trial` (locks order → subscription): if the workspace has no
   `TrialPurchase`, create it from the snapshot stored on the order at checkout (`BillingOrder` gains
   `trial_price_paise`, `trial_days`, `trial_discount_percent`, `trial_offer_days_after_trial`, all
   null for plan orders), set the subscription to
   `trialing`, plan = trial plan, `trial_ends_at = paid_at + days`, issue the GST invoice (description
   "14-day trial of the Complete plan", period = the trial). If a `TrialPurchase` already exists (second
   tab paid too, late webhook), mark the order paid **and refund it in full** through Razorpay
   (`refund_payment`, idempotent: refund id stored on the order; notes `reason: duplicate_trial`), log a
   warning, and don't issue an invoice.

### Offer / plan checkout
1. `checkout/` creates the Razorpay subscription (interface above) and the `AutopayCheckout`.
2. Checkout in subscription mode. Verify (signature `payment_id|subscription_id`, subscription belongs to the
   workspace) then fetch the subscription:
   - `authenticated` or `active` → **confirm** (below).
   - otherwise: return the subscription unchanged (the UI shows "confirming"); webhooks finish it.
3. Webhooks `subscription.authenticated` / `subscription.activated` → confirm. `subscription.charged` →
   existing behaviour (full charges, invoices). Unknown subscription ids are ignored as today.
4. **Confirm** (idempotent, locks `AutopayCheckout` → subscription → `TrialPurchase`):
   - Find the first payment: for `addon`, the subscription's paid invoice (`fetch_subscription_invoices`)
     with its `payment_id` and `amount_paid`; for `offer_id`, the first `subscription.charged`
     payment (the confirm then happens on charged). The amount must equal `first_charge_paise`,
     otherwise: don't grant, log an error, leave the checkout `created` for the owner to check.
   - Offer checkout: the offer is checked (not used, not ended) when the checkout is **created**. An
     approval that arrives after the offer window closed is still honoured, because the customer saw
     and paid that price; it is logged. A second offer checkout can't be confirmed once
     `TrialPurchase.offer_used_at` is set: it is treated like "captured but not valid" (refund in full).
   - Set `Subscription`: plan, interval, `status=active`, `provider=razorpay`, `prepaid=false`,
     `razorpay_subscription_id`, `current_period_start = now` (offer: `max(now, trial_ends_at)` is only for
     the end date), `current_period_end = first_period_end` (offer) or Razorpay's `current_end`.
   - Issue the invoice for the first payment once (keyed on `payment_id`; offer: `list_price_paise`,
     `discount_paise`, `promo_code=""`, description "Plan name, first month at P% off").
   - `TrialPurchase.offer_used_at = now`, `offer_checkout = this`.
5. **Payment captured but mandate not valid.** A reconcile task (every 10 min) looks at `AutopayCheckout`
   rows `created` for more than 30 minutes: fetch the subscription; `authenticated`/`active` → confirm;
   a captured first payment while the subscription is `cancelled`/`expired`/`completed`, or not
   authenticated an hour after the payment (UPI mandates can register late) → refund in full
   (`refund_payment`, idempotent), status `refunded`; nothing captured after 24 hours →
   `abandoned` (cancel at Razorpay, retried until confirmed).
6. **Failed later charges**: Razorpay `pending` (retries T+1..T+3) → our `pending` with a fixed
   4-day grace from the period end, then `halted`; see "State machine".

## Once per business

A trial checkout is refused with 409 `trial_already_used` when any of these already has a
`TrialPurchase` (any workspace, including deleted ones):
- this workspace;
- the workspace's owner account (`owner` FK) or the owner's email (case-insensitive);
- any WhatsApp number connected to this workspace (E.164 display number) that is in a
  `TrialPurchase.whatsapp_numbers` list or is currently connected to another workspace with a
  `TrialPurchase`.
Limits (report to the owner): a new account with a new email and a new number can buy again; numbers
connected only after the purchase in the earlier workspace and then removed there are missed.

The numbers are checked again when the first-month offer is offered and checked out (no offer when a
number connected now belongs to another business's trial) and at its confirmation. A conflict found
only at confirmation (the number was connected after the offer checkout was created) doesn't undo
the payment: the customer saw and paid the half price, so the month is granted and the checkout is
flagged "Needs attention" in admin (owner decision, 24 Dec 2026). The numbers connected at offer time
are added to the purchase's list.

## Emails (`common/templates/emails/`, all amounts from the data)

- `billing_trial_started` — receipt and what happens next (trial end date, offer percent and end).
- `billing_trial_ending` — 3 days and 1 day before `trial_ends_at` (unless a plan is already active):
  the first-month offer with real prices.
- `billing_offer_ending` — 2 days before `offer_ends_at` if unused and no plan is active.
- `billing_first_charge_upcoming` — 3 days before the first full charge of an auto-pay plan (offer
  month or not): date and amount. (Razorpay also sends its own pre-debit notice.)
Sent once each (a key on the row, like `renewal_reminder_key`), to the owner(s) and billing email, from
the hourly/daily task, with `transaction.on_commit` Celery tasks as elsewhere.

## Tasks (beat, `billing.*`)

- `billing.expire_trials` (exists): also handles paid trials (they are `trialing`).
- `billing.reconcile_autopay_checkouts` every 10 minutes.
- `billing.end_cancelled_autopay` hourly: `active` auto-pay rows with `cancel_at_period_end` and
  `current_period_end <= now` whose Razorpay subscription is cancelled → `cancelled`.
- `billing.send_trial_emails` daily 09:00 IST (trial ending, offer ending, first charge upcoming).

## Dashboard

- **Gate for `awaiting_payment`:** a banner on every page ("Start your N-day trial for ₹X" from
  `trial_offer`), a trial checkout dialog with terms (amount today, what it includes, the trial end
  date, "no automatic charge after the trial", how the first-month offer works), and disabled send
  actions with the reason (inbox composer, campaigns, automations/flows, store). Connecting WhatsApp
  stays available.
- **Plans page:** Monthly/Annual only (no Auto-pay/Pay once, no promo field). With an offer:
  normal price crossed out, offer price beside it, "for your first month", then "₹Y a month from
  {date} by auto-pay". Before payment, a terms block from `CheckoutSession.terms`: amount today, next
  charge date and amount, how often, "Cancel any time in Billing; you keep access until the end of the
  paid month and won't be charged again." UPI note: a mandate above ₹15,000 can't use UPI AutoPay and a
  card asks for approval on each such charge (computed from `recurring_charge_paise`, never promised
  otherwise). Clear message when Razorpay reports a method unavailable.
- **Subscription card / cancel dialog:** awaiting payment, paid trial (ends on, offer until),
  offer month (half price paid, next charge on/amount), cancelled at period end.
- **Copy rules:** never "free". Remove "free trial", "14-day free" etc. everywhere. GST copy follows the
  existing rule (hidden when the rate is 0).
- **Mock mode:** the same flow with seeded data (new demo sign-ups start `awaiting_payment`; the seeded
  demo workspace stays as it is).

## Landing and site pages

- No "free trial" anywhere: Hero, Navbar, Pricing, FinalCta, `config/site.ts`, pricing calculator,
  setup checklist, Terms, NotFound, Register, JSON-LD, meta tags.
- Trial price and days come from `public-plans.trial` after hydration; server render and first client
  render show price-free copy ("Start your trial"), and the same when the API is slow or down.
- Terms page: the trial and first-month rules in plain words; list every change for the owner's
  review.

## Not in scope

Refunds requested by customers (the owner refunds in the Razorpay dashboard), Cashfree for the trial,
changing existing customers' plans, trial abuse beyond the checks above.

## Open points and Razorpay limits (23 Dec 2026)

- **Mechanism not final.** Razorpay's docs both document `addons` as the upfront amount (including
  "Future start + Upfront Amount") and call Add-Ons deprecated in the FAQ; the owner is asking Razorpay
  support, and Step 0's test checkouts are pending. Build both implementations behind the interface;
  `BILLING_OFFER_MECHANISM` defaults to `addon`. `offer_id` needs a Razorpay dashboard Offer per plan
  (percentage, 1 cycle) whose percent equals `first_month_discount_percent`; the subscription is refused
  if the amounts differ.
- **UPI AutoPay** allows mandates up to ₹15,000 (plan amount + upfront amount at checkout). Cards above
  ₹15,000 need the customer's approval on each debit. With today's prices (before GST) Complete annual
  (₹19,190) can't use UPI and won't renew silently on a card; Seller annual (₹14,390) and Marketer annual
  (₹9,590) are under the limit only while GST is off. The UI states this from the amounts, never as a
  promise.
- UPI subscriptions are "early access" at Razorpay, debit cards are limited to some banks, and methods are
  switched on per account: the UI shows Razorpay's error when a method is unavailable.
- Failed charges: Razorpay `pending` with retries on T+1..T+3, then `halted`; missed charges are not
  retried. UpChatz maps them as today (`pending` entitled, `halted` restricted).

## Step 0 result (Razorpay test mode, card, 23 Dec 2026)

- A subscription with `start_at` one month ahead and one add-on of half the plan amount: after the card
  approval it is `authenticated` (not `active`), `paid_count` 0, `current_start`/`current_end` null,
  `charge_at = start_at`. The add-on invoice is `paid` for exactly the add-on amount (99950 of 199900
  paise), payment captured, card token saved. UPI not tested yet.
- Therefore the offer month is granted only when the subscription is `authenticated`/`active` **and** a
  paid add-on invoice of exactly `first_charge_paise` with a captured payment exists. Our own period runs
  from the confirmation to `first_period_end` (Razorpay's period fields are null until the first full
  charge, and must not overwrite ours). The first full charge (`activated`/`charged`) continues the period
  with no gap and no duplicate invoice.
- Razorpay's hosted subscription page then shows the plan amount as "billed for this month". Customers
  never go there: our dialog, screens and emails state the discounted amount paid and the next charge.
- Still a go-live blocker: Razorpay support must confirm add-ons work in live mode (the FAQ calls them
  deprecated). The `offer_id` fallback stays implemented.

## State machine

Every change of `Subscription.status` goes through `apps/billing/transitions.py`. Its rules:

- **Access needs money.** A workspace becomes `active` only through `grant_paid_period`: a
  captured payment (the first payment of a checkout, of exactly the snapshot amount; a
  `subscription.charged` whose payment is `captured` and has an id) or a paid order (prepaid).
  A paid trial becomes `trialing` through `start_trial`. Approving a mandate
  (`subscription.authenticated`, or `activated` with `paid_count` 0) is never a payment.
  `grant_paid_period` always clears `payment_grace_ends_at` and `trial_ends_at`.
- **A grace is short, fixed and only for a paying customer.** `start_payment_grace` moves an
  activated subscription (never a checkout in progress, never a halted one) to `pending` until
  `payment_grace_ends_at` = the later of the paid period's end and the failure (Razorpay's
  event time) + 4 days (Razorpay retries on T+1..T+3, plus a day for a slow webhook). It is set
  once and never moved while `pending`, by later events or by new checkouts (a deadline left on
  an `active` row by older code is replaced). A plan change whose first charge isn't captured
  when it starts gets the same grace from its start. At a grace's end the hourly
  `billing.end_cancelled_autopay` asks Razorpay first: a paid retry whose webhook was lost is
  recorded (invoice and period); otherwise the row is `halted`. If Razorpay can't be reached
  it tries again each hour and halts anyway 24 hours after the deadline. It also gives a
  deadline (now + 4 days) to any activated `pending` row that has none (rows from before this
  rule: also the data migration `0017_backfill_payment_grace`).
- **A failure never takes away a paid period.** `pending`/`halted` are ignored while the
  running period is covered by a captured payment's invoice, and when Razorpay created the
  failure at or before the last captured charge (`Subscription.last_charged_at`): a redelivered
  old failure changes nothing.
- **Access never outlasts the paid period by more than the grace, even with no webhooks.**
  Every hour, an active auto-pay plan whose period ended more than 2 hours ago is checked at
  Razorpay: a payment for the new cycle (a paid invoice we haven't recorded, with a captured
  payment, starting no earlier than the period end, of exactly the plan's charge; an older
  cycle's unrecorded payment never pays a new one) is recorded as usual; a subscription Razorpay ended is `expired`; anything else (no answer,
  `pending`, `halted`, `paused`) starts the grace from the period end. This covers the offer
  month whose first full charge never arrives. An active auto-pay row with no period end at
  all (older code, or a Razorpay entity without dates) is asked about at Razorpay each hour:
  when Razorpay shows a paid period running (`active`, `paid_count` ≥ 1, `current_end` in the
  future) that period is recorded, and the checks above apply from its end; otherwise the row
  is left as it is and logged for the owner, as an error at most once a day per row and a
  warning on the other runs (ending such rows is a separate, approved step).
  A plan cancelled at period end ends when its
  period is over and Razorpay shows it cancelled, completed, expired, halted, pending or paused.
- **A checkout never grants anything.** `start_checkout` records the open Razorpay
  subscription; only a trial shows `pending` meanwhile (a trial is entitled anyway). Razorpay's
  `pending`/`halted` for a checkout in progress change nothing. `forget_checkout` drops it. A
  checkout started while a plan is retrying a failed charge doesn't touch that plan: the
  retrying subscription stays the workspace's (its grace runs on) and is cancelled only when
  the new checkout is paid (`replaces_razorpay_subscription_id`). Only the newest such tab
  counts: an earlier one is abandoned and cancelled at Razorpay when the next opens, so a
  payment that still lands on it is refunded as a stray payment, never granted, whether it
  is seen by its webhook (also when the tab is dropped while that webhook confirms it),
  Checkout's return or reconcile. When the cancel of an abandoned tab is confirmed, its
  payments at Razorpay are read once and a captured one is refunded (if they can't be read,
  the cancel is marked unconfirmed again and reconcile repeats both), so a tab paid with no
  webhook and no return is refunded too. A tab with a refund due or a mismatch (`problem`)
  isn't dropped: reconcile still settles it.
- **Ending clears what kept access.** `end_access` sets `halted`, `cancelled` or `expired` and
  clears `cancel_at_period_end` and the grace.
- **A paying customer keeps what was paid.** A cancellation (by the owner, at Razorpay, by the
  bank) during a period that a captured payment covers keeps `active` with
  `cancel_at_period_end` until that period ends (`keep_until_period_end`). A charge never
  shortens a paid period, with one exception: a period we estimated (one interval) for a
  payment before Razorpay sent its dates (Checkout's return, the safety net) takes Razorpay's
  dates when that same payment's `charged` arrives, even a shorter month, because that is what
  Razorpay billed; the row and the payment's invoice then show the same period, so the period
  counts as paid. A charge that arrives after the plan was cancelled or expired (a
  delayed webhook) restores `active` until Razorpay's period end, without renewal.
  `activated` for an already activated subscription changes nothing: only the captured charge
  moves the period, whichever arrives first. The offer's add-on payment, seen again in a
  `charged` event, never moves the offer month or its invoice.
- **Money we don't honour is returned.** A captured charge on a subscription we gave up on
  (abandoned, refunded, mismatched) or that a newer plan replaced is refunded in full and the
  subscription cancelled; each such payment is a `StrayPayment` row, retried every 10 minutes
  until refunded (admin: Billing → Stray payments). Cancellations at Razorpay are retried
  until confirmed (`razorpay_cancelled_at`, `replaced_cancelled_at`). A first payment of
  another amount than the snapshot (offer or full price) isn't granted; its mandate is
  cancelled and the checkout flagged ("Mismatch"), the payment left for the owner.
- **The once-per-business number check at confirm** (a number of another business's trial
  connected after the offer checkout was created) doesn't take back the half-price month the
  customer saw and paid: it is granted and the checkout flagged "Needs attention" in admin.
- Unknown Razorpay subscription ids are ignored (states without one: awaiting payment, a trial
  without a checkout, prepaid). Every webhook may arrive twice or out of order; tasks may run
  twice. The outcome is the same.
- The admin shows a subscription's billing fields read-only; "End access now" (an admin
  action) ends access (`cancelled`), drops waiting plan changes and cancels the auto-pay at
  Razorpay (recorded, retried until confirmed). A charge that still arrives afterwards is
  refunded as a stray payment and never restores the plan. Giving access by hand isn't
  possible: the business pays.
- A plan change takes over only while the workspace is still on the subscription it replaces
  (otherwise it is dropped and cancelled); a new immediate checkout drops waiting changes. A
  change Razorpay doesn't know is dropped; one that can't be checked for a whole grace takes
  over unpaid, so its grace ends it. A change's first charge captured more than 10 minutes
  before its start is kept for it: the webhook answers `logged` and stores the payment id on
  the change (`first_payment_id`, only for a payment of exactly the snapshot amount; a second,
  different early charge is refunded). When the change takes over (the hourly task, or its
  activation webhook) its first charge is invoiced once, keyed on the payment id, for the
  change's first period: Razorpay's earliest paid invoice of exactly the snapshot amount, else
  the kept payment (which also counts the change as paid). If Razorpay's invoices can't be
  read, the hourly task waits up to 24 hours from the start (the old, paid plan stays
  meanwhile), then takes over with the kept payment, if any. A change dropped before its start
  (the owner cancels, another change is approved, the admin ends access, Razorpay cancels or
  halts it, or the workspace moved on) refunds its kept charge as a stray payment.
  While an approved change waits, a new captured charge on the old subscription (cancelled at
  its period end) for a cycle after the running period (its `current_start`, else the
  payment's time, no earlier than the period end less an hour) is refunded and that
  subscription cancelled at Razorpay at once: the old paid period runs on and the change
  starts at its end, so nothing is paid twice for the same time. A charge for a time inside
  the running period (e.g. a delayed `charged` for the payment that bought it) takes the
  usual path and is invoiced.

Entitled (plan features and limits): `trialing`, `pending`, `active`. Restricted: `halted`,
`cancelled`, `expired`, and `awaiting_payment` (one WhatsApp number). Sending: `trialing`, `pending`,
`active` only (`awaiting_payment` → `trial_required`; `halted`, `cancelled`, `expired` → `plan_ended`,
"When access ends"). The table's last column is whether the workspace can send after the event.

States used below: `awaiting` (new workspace), `awaiting_checkout` (with a full-price checkout
open), `trial_paid` / `trial_free` (paid trial / legacy free trial), `trial_checkout` (a
checkout open during a trial: `pending`), `retry` (an activated plan whose renewal failed at its
period end: `pending` with a grace), `change_pending` (a plan change that started before its
first charge: `pending` with a grace), `active_autopay` (a paid period still running),
`active_due` (a paid period that has just ended: the renewal is due), `active_unpaid` (an
`active` row with no captured payment for its period), `active_prepaid`, `offer_month` (the
discounted month running), `offer_month_due` (it has just ended: the first full charge is
due), `active_cancelling` (paid, cancelled at period end), `active_with_change` (paid, cancelled
at period end, with an approved plan change), `active_short_month` (a full-price plan confirmed
on our 30-day estimate, then Razorpay's `charged` for that payment gave a 28-day cycle),
`active_no_end` (an `active` auto-pay row with no period end, Razorpay showing a paid period
running), `halted`, `cancelled`, `expired` (these three after their period ended), `halted_running`
(`halted` while its unpaid period end is still ahead).

Events: Razorpay webhooks `authenticated`, `activated`, `charged` (captured / not captured),
`pending`, `halted`, `cancelled`, `completed`; `checkout_started`; `abandoned` (reconcile, 24 h
without a payment); `verify_paid` (Checkout's return, payment captured); `owner_cancel_now` /
`owner_cancel_end`; `trial_order_paid`; `trial_paid_again` (a second trial order paid); the
hourly task at a plan change's start (`change_due_paid` / `_unpaid` / `_ended` at Razorpay),
at a grace's end (`grace_expiry`), at a cancelled plan's period end (`period_end`), and 3 hours
after a period ended with nothing recorded (`safety_net`); `trial_expiry`; `prepaid_expiry`;
`older_tab_paid` (two checkout tabs opened during a retry, the older one paid anyway);
`charged_next_cycle` (a captured renewal for the cycle after the running period);
`change_charged_early` (a plan change's first charge captured long before its start, then the
hourly task at its start).

| State | Event | Status after | Invoice | Grace after | Refund | Sending after |
|---|---|---|---|---|---|---|
| awaiting | checkout_started; owner_cancel_now/end; trial_expiry; grace_expiry | awaiting_payment | no | none | no | no (`trial_required`) |
| awaiting | charged (unknown subscription) | awaiting_payment | no | none | no | no (`trial_required`) |
| awaiting | trial_order_paid | trialing | yes | none | no | yes |
| awaiting_checkout | authenticated, activated (no captured payment) | awaiting_payment | no | none | no | no (`trial_required`) |
| awaiting_checkout | charged (captured); verify_paid | active | yes | none | no | yes |
| awaiting_checkout | charged (not captured); pending, halted | awaiting_payment | no | none | no | no (`trial_required`) |
| awaiting_checkout | cancelled, completed; abandoned; owner_cancel_now | awaiting_payment (checkout forgotten) | no | none | no | no (`trial_required`) |
| trial_paid / trial_free | checkout_started | pending | no | none | no | yes |
| trial_paid / trial_free | trial_expiry | expired | no | none | no | no (`plan_ended`) |
| trial_paid | trial_paid_again | trialing | no | none | yes (the second order) | yes |
| trial_paid | owner_cancel_end; grace_expiry; charged (unknown subscription) | trialing | no | none | no | yes |
| trial_paid | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| trial_checkout | authenticated; charged (not captured); pending, halted; grace_expiry | pending (unchanged) | no | none | no | yes |
| trial_checkout | verify_paid (offer approved and paid) | active | yes | none | no | yes |
| trial_checkout | cancelled; abandoned; owner_cancel_end | trialing | no | none | no | yes |
| trial_checkout | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| trial_checkout | trial_expiry | expired | no | none | no | no (`plan_ended`) |
| retry | authenticated, activated; charged (not captured); pending; checkout_started | pending | no | unchanged | no | yes |
| retry | charged (captured) | active | yes | none | no | yes |
| retry | halted; grace_expiry | halted | no | none | no | no (`plan_ended`) |
| retry | cancelled (at Razorpay) | expired | no | none | no | no (`plan_ended`) |
| retry | owner_cancel_now/end | cancelled | no | none | no | no (`plan_ended`) |
| retry | older_tab_paid | pending | no | unchanged | yes (the older tab's payment) | yes |
| change_pending | activated; pending; checkout_started | pending | no | unchanged | no | yes |
| change_pending | charged (captured) | active | yes | none | no | yes |
| change_pending | halted; grace_expiry | halted | no | none | no | no (`plan_ended`) |
| change_pending | cancelled, completed (at Razorpay) | cancelled | no | none | no | no (`plan_ended`) |
| active_autopay | authenticated, activated; charged (not captured) | active (period unchanged) | no | none | no | yes |
| active_autopay | charged (captured, renewal) | active (period moved on) | yes | none | no | yes |
| active_autopay | pending, halted (period paid and running: stale) | active | no | none | no | yes |
| active_autopay | cancelled, completed; owner_cancel_end | active, cancel at period end | no | none | no | yes |
| active_autopay | checkout_started | active (409 `subscription_active`) | no | none | no | yes |
| active_autopay | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| active_autopay | grace_expiry, trial_expiry, safety_net | active | no | none | no | yes |
| active_due | pending; safety_net | pending | no | set | no | yes |
| active_due | halted | halted | no | none | no | no (`plan_ended`) |
| active_due | charged (captured) | active | yes | none | no | yes |
| active_due | cancelled, completed (no dates) | expired | no | none | no | no (`plan_ended`) |
| active_short_month | cancelled (no dates) | active, cancel at period end (Razorpay's end) | no | none | no | yes |
| active_short_month | pending (paid, ignored) | active | no | none | no | yes |
| active_no_end | safety_net | active (Razorpay's paid period recorded) | no | none | no | yes |
| active_unpaid | cancelled | cancelled | no | none | no | no (`plan_ended`) |
| active_unpaid | halted | halted | no | none | no | no (`plan_ended`) |
| active_prepaid | checkout_started | active (a plan change from its period end) | no | none | no | yes |
| active_prepaid | owner_cancel_end; charged (unknown subscription) | active | no | none | no | yes |
| active_prepaid | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| active_prepaid | prepaid_expiry | expired | no | none | no | no (`plan_ended`) |
| offer_month | authenticated, activated; pending, halted (stale) | active (period unchanged) | no | none | no | yes |
| offer_month | cancelled; owner_cancel_end | active, cancel at period end (cancelled at Razorpay at once) | no | none | no | yes |
| offer_month | charged (first full charge) | active (period moved on) | yes | none | no | yes |
| offer_month | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| offer_month | grace_expiry | active | no | none | no | yes |
| offer_month_due | pending (first full charge failed); safety_net | pending | no | set | no | yes |
| offer_month_due | halted | halted | no | none | no | no (`plan_ended`) |
| offer_month_due | charged (first full charge) | active | yes | none | no | yes |
| offer_month_due | cancelled (no dates) | expired | no | none | no | no (`plan_ended`) |
| active_cancelling | pending, halted, cancelled (paid, ignored) | active | no | none | no | yes |
| active_cancelling | checkout_started | active (a plan change from its period end) | no | none | no | yes |
| active_cancelling | period_end | cancelled | no | none | no | no (`plan_ended`) |
| active_cancelling | charged (captured) | active, still cancel at period end (period moved on) | yes | none | no | yes |
| active_with_change | cancelled (old subscription) | active | no | none | no | yes |
| active_with_change | change_due_paid | active (new plan, its period) | no | none | no | yes |
| active_with_change | change_due_unpaid | pending (new plan, grace from its start) | no | set | no | yes |
| active_with_change | change_due_ended (new halted/ended) | cancelled (change dropped) | no | none | no | no (`plan_ended`) |
| active_with_change | charged (captured, old subscription, a time inside the running period) | active (period moved on) | yes | none | no | yes |
| active_with_change | charged_next_cycle (captured, old subscription, the cycle after the running period) | active (period unchanged; old subscription cancelled at Razorpay) | no | none | yes (that charge) | yes |
| active_with_change | pending, halted (old subscription, paid: ignored) | active | no | none | no | yes |
| active_with_change | change_charged_early | active (new plan from its start) | yes (once) | none | no | yes |
| halted | authenticated, activated, pending; checkout_started; then pending for that checkout | halted | no | none | no | no (`plan_ended`) |
| halted | charged (captured) | active | yes | none | no | yes |
| halted | cancelled, completed (at Razorpay) | expired (its period end passed) | no | none | no | no (`plan_ended`) |
| halted_running | cancelled, completed (at Razorpay) | cancelled (its period end still ahead) | no | none | no | no (`plan_ended`) |
| halted | owner_cancel_now | cancelled | no | none | no | no (`plan_ended`) |
| cancelled / expired | activated, pending, halted; checkout_started; trial_expiry | unchanged | no | none | no | no (`plan_ended`) |
| cancelled / expired | charged (captured, delayed) | active until Razorpay's period end, no renewal | yes | none | no | yes |

Impossible or ignored, and why:
- Razorpay events for `awaiting`, `trial_paid`, `trial_free`, `active_prepaid`: there is no
  Razorpay subscription, so an id that reaches us is unknown and ignored (rows above check it).
- `verify_paid` and `abandoned` exist only for states with an open checkout.
- `change_due_*` exist only with an approved plan change; `period_end` only with
  `cancel_at_period_end`; `prepaid_expiry` only for prepaid plans.
- A `charged` for an `addon` offer checkout before approval can't happen (its upfront amount is
  an invoice paid at approval; charges start at `start_at`).
- Refunds don't change status: they happen for payments that were never honoured (a duplicate
  trial, a superseded or abandoned checkout, a mandate that never became valid, a charge on a
  replaced subscription).

`apps/billing/tests/test_billing_state_machine.py` holds the same table (`TABLE`) and runs every
row with each event delivered twice; it also checks `can_send`/`send_block_reason` and
`access_ended_at` after every row.

## When access ends

Decided by the owner on 24 Dec 2026: when the trial or plan ends, the workspace can't send anything,
inbox replies included.

**The rule.** Access has really ended exactly when `Subscription.status` is `halted`, `cancelled` or
`expired`. Only `transitions.end_access` / `end_access_rows` set those statuses, at these moments
(State machine above): a trial's end (`billing.expire_trials`, at `trial_ends_at`), a prepaid
period's end (`billing.expire_prepaid`, at `current_period_end`), a plan cancelled at period end once
its period is over and Razorpay shows it ended (`billing.end_cancelled_autopay`), the end of the
fixed payment grace (`payment_grace_ends_at`), Razorpay ending an unpaid subscription, the owner's
"Cancel immediately", and the admin's "End access now". Sending follows the status, like the plan
features, so a reply can still go out between a deadline and the task run that ends the row (the
tasks run hourly; tests pin both sides of each deadline).

Never blocked: `trialing`; `active`, including a plan cancelled within its paid period and the
half-price first month (both are `active` with `cancel_at_period_end`: every cancellation during a
period covered by a captured payment goes through `keep_until_period_end`, so a still-paid row is
never `cancelled`); `pending`, i.e. a checkout open during the trial and the fixed payment-retry
grace. A `cancelled` row always means access ended: by the owner's choice to end now, the admin, the
period end, or a period no captured payment covers.

**`Subscription.access_ended_at`** is set by `end_access`/`end_access_rows` when a row stops being
entitled (kept when an ended row only moves between ended statuses) and is never cleared, so it is
the latest end. Migration `0019` fills it for rows that had already ended (their `updated_at`); a row
that ends without it (older code during a rolling deploy) still blocks, and a new paid period or trial
on such a row records the restart moment (`transitions.note_unrecorded_end`).

**Sending path (`apps.inbox.sending`).**
- `send_message` raises `PlanEnded` (409 `plan_ended`, "Your plan has ended. Choose a plan to reply.")
  before storing anything, for every source and content type (text, media, template, interactive).
- Dispatch (`inbox.dispatch_message`) checks again, then re-reads the row with a shared lock
  (`entitlements.locked_send_state`, `SELECT … FOR SHARE`) and calls Meta while holding it. Ending
  access updates the row, so it waits for a send already at Meta, and every later check sees the ended
  status: no message reaches Meta after the end commits. Shared locks don't block other sends.
- A stopped message is `failed` with `error_code` `plan_ended` and `error_message` "Not sent: your plan
  had ended" (never a Meta error, no retry, no Meta call or media upload).
- Resubscribing never sends old messages: a message created before `access_ended_at` is refused at
  dispatch even when the plan is active again.

**Other senders.** Welcome, away and new-contact rules that send are skipped with the reason (a skipped
run doesn't count toward cooldowns). Keyword rules, chatbot flows, the shop, offers and the store are
already off (no plan features). Opt-in button replies record the consent and skip the reply. Running
campaigns pause at their next batch and due scheduled campaigns pause instead of starting, with
"Your plan has ended, so sending was paused. Choose a plan to send the rest of this campaign."; their
already queued messages fail as above. Seller alerts from the platform number are not affected.

**Exception: buyer updates.** System-generated updates about an order placed before `access_ended_at`
still go out (the buyer isn't at fault): `apps.orders.buyer.send_to_buyer(…, order_update=True)` passes
`sending.OrderUpdate(order_placed_at=order.placed_at)`; the message stores `Message.order_placed_at`. `Order.placed_at` is when the buyer placed the order (the first move out of checkout into `pending_payment`, `requested`, `confirmed` or `needs_attention`), not when checkout started; an order still in checkout (null) is never exempt. Orders migration `0005` fills it from each order's timeline (orders without a placing status change stay null). The "shipped" update keeps the seller's courier (≤ 100), AWB (≤ 64) and https tracking link (valid, ≤ 500), checked in `lifecycle.transition` for every caller. Campaign recipients stopped this way pause the campaign at once.
Only these senders pass it:
- `orders.notifications.notify_buyer`: order status updates (confirmed, packed, shipped, delivered,
  cancelled), booking confirmed, rescheduled and cancelled, booking reminders (hours before, the day
  before) and payment reminders with the open link; after the end without the seller's cancellation
  reason;
- `orders.checkout.create_and_send_payment_link`: the payment link;
- `orders.checkout._checkout_done`: the paid booking request acknowledgement (an order's confirmation
  goes through `notify_buyer`);
- `orders.checkout._flag_paid_order`: "we received your payment" for a paid order the store must check.
`send_message` refuses `order_update` with any source but `commerce` or with an agent (`sent_by`)
(`ValueError`), and dispatch exempts a stored message only when it is `commerce`, has no agent and its
order was placed before a known `access_ended_at` (unknown: blocked). Checkout steps, the shop menu,
order views and replies to the buyer's taps are not updates.

**Keeps working:** receiving and storing incoming messages, the inbox and history, contacts, billing,
STOP opt-outs (recorded, no reply), internal notes, connecting WhatsApp.

**Dashboard.** With `send_block_reason = plan_ended` the inbox reply box is replaced by "Your plan has
ended" with "Choose a plan" (owners and admins; other members: "Ask your workspace owner to choose a
plan."). A 409 `plan_ended` while a chat is open keeps the failed reply with its reason and refetches the
subscription. The subscription refetches whenever the tab regains focus and after checkout, so a new
plan unlocks sending without a new login. A message that failed with `plan_ended` reads "Not sent: your
plan had ended" (no WhatsApp error code).
