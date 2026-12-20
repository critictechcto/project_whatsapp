# Promo codes for UpChatz plans

Discounts on UpChatz's own subscription plans. They have nothing to do with `apps.offers`, which
holds the offers sellers give their own buyers. Everything lives in `apps.billing`.

## Rules

- A code takes a percentage off **one monthly period bought with "pay once" on Razorpay**. Auto-pay,
  annual plans and the dormant Cashfree path never take a code, and Razorpay Offers aren't used:
  UpChatz works out the amount and creates a normal one-time Razorpay order for it.
- The next month costs the full price. No screen, email or invoice may suggest the discount
  continues.
- A workspace can use one code, once, ever (across all codes), and only if it has never paid UpChatz:
  no paid `BillingOrder`, no `Invoice`, and a `Subscription` with a blank `provider` and no
  `activated_at`. A trial isn't a payment. A cancelled or lapsed paid plan is.
- Codes don't stack. Several codes can be active at the same time with their own percentage, plans,
  dates and limit.
- Only the workspace owner, who is the one able to check out, can check or use a code.
- No code is seeded. The percentage has no default and product copy never names one.

## Data

`PromoCode`: `code` (stored normalised: NFKC, trimmed, upper case; 3 to 32 characters `A-Z 0-9 - _`;
unique), `percent_off` (whole number, 1 to 90, no default), `plans` (many to many; empty = every
active plan), `valid_from`, `valid_until` (both optional), `max_uses` (optional, at least 1),
`is_active`, `note` (internal).

`PromoRedemption`: one row per confirmed discounted payment that counted as a use: `promo_code`
(PROTECT), `workspace` (one to one, SET_NULL so uses still count), `billing_order` (one to one), plan,
list price, discount, amount paid, `redeemed_at`.

`PromoHold`: at most one per workspace: `promo_code`, `expires_at`. It reserves a use while a
customer is paying.

`BillingOrder` and `Invoice` snapshot `promo_code` (text on the invoice), `list_price_paise` and
`discount_paise` (both before GST); `BillingOrder` also keeps `discount_percent`. Editing or turning
off a code never changes an existing order or invoice. Orders and invoices without a code are
exactly as before (null list price, 0 discount).

## Money

Integer paise. `list` is the plan's price before GST (`Plan.price_paise("monthly")`).

1. `discount = round_half_up(list * percent / 100)` to the nearest paisa. This is the only rounding
   of the discount.
2. `subtotal = list - discount`.
3. GST, when `BILLING_GST_ENABLED`, is computed on `subtotal` (`invoices.compute_gst`).
4. `amount_paise = subtotal + GST` is the Razorpay order amount. It must be at least 100 paise
   (Razorpay's minimum); a smaller amount is refused before anything is created.

The invoice repeats the order's list price, discount and subtotal. If the GST setting changed between
order and payment, the invoice total is still the amount paid, and the list price and discount are
scaled so that `list - discount = subtotal` holds (a database constraint).

The client sends a code and a plan, never an amount. The server recomputes everything at checkout.
A payment is compared with the order's own `amount_paise`, never with a plan price.

## Limits and concurrency

- Checkout validates the code while holding row locks (the subscription, then the code), and creates
  or moves the workspace's `PromoHold` for 30 minutes in the same transaction. Uses taken =
  redemptions + unexpired holds of other workspaces; a checkout that would exceed `max_uses` is
  refused. No lock is held during the call to Razorpay. If that call fails, the hold is released.
- An abandoned checkout frees its use when the hold expires. Checking out without a code (or with
  auto-pay) releases the hold at once.
- The same workspace, code, plan and amounts reuse the open Razorpay order while Razorpay says it is
  unpaid. If Razorpay says it was paid, it is fulfilled and the answer is 409 `already_paid`. An
  order Razorpay doesn't know is marked failed and replaced.
- Locks are always taken in this order: billing order, subscription, promo code. After Razorpay has
  answered, checkout checks the code again under the same locks before it stores the order.
- The redemption is written in `services.fulfil_order`, in the transaction that marks the order paid,
  so the return page, the webhook and polling record it once between them.
- **A customer who paid always gets their plan**, even if the code has expired, been turned off or
  filled up since. Razorpay can't cancel an unpaid order, so a late payment may take a code one past
  its limit (still recorded as a use), and an older discounted order paid after the workspace already
  used a code is honoured without a second redemption. Both are logged as warnings and visible in
  the admin. Reuse limits this to one discounted order per plan and workspace.

## API

### `POST /api/v1/billing/promo-codes/check/` (owner)

Operation `billing_promo_codes_check_create`. Request `{"code": "..."}`. Changes nothing and reserves
nothing. Response 200, `PromoCodeQuote`:

```json
{
  "code": "WELCOME",
  "percent_off": 10,
  "interval": "monthly",
  "payment_mode": "one_time",
  "plans": [
    {
      "plan_id": "sell",
      "list_price_paise": 100000,
      "discount_paise": 10000,
      "price_paise": 90000,
      "amount_paise": 90000
    }
  ]
}
```

`plans` holds the eligible plans that can be bought monthly now. A plan whose discounted amount would
be under Razorpay's minimum is left out. `list_price_paise`, `discount_paise`
and `price_paise` are before GST; `amount_paise` is what would be charged, GST included when GST is
on.

### `POST /api/v1/billing/subscription/checkout/`

`CheckoutRequest` gains the optional string `promo_code`; blank means no code (at the check endpoint
a blank code is `promo_code_invalid`). The session is unchanged; `amount_paise`
and `description` are those of the discounted order.

### Invoices

`Invoice` gains `list_price_paise` (integer or null), `discount_paise` (integer, 0 without a code)
and `promo_code` (string, `""` without a code). The PDF shows the list price, the discount with its
code, then the subtotal/GST/total lines.

### Errors

All 409 in the usual envelope with `details` null, checked in this order:

| code | when |
| --- | --- |
| `promo_code_invalid` | unknown, badly formed, turned off or not started yet. The same message for all, so nothing is revealed |
| `promo_code_not_applicable` | auto-pay, annual or Cashfree |
| `promo_code_expired` | past `valid_until` |
| `promo_code_already_used` | the workspace has already used a code |
| `promo_code_new_customers_only` | the workspace has paid UpChatz before, without using a code |
| `promo_code_used_up` | `max_uses` reached, holds included |
| `promo_code_wrong_plan` | not for the chosen plan, no eligible plan can be bought now, or the amount would be under 100 paise |

At checkout these come before the usual 409s about the billing profile and the plan's price.

`already_paid` (409, checkout only): the open discounted order turned out to be paid; the plan is
active, so the client reloads the subscription.

Checks and checkouts that carry a code share a throttle per user and per workspace (429 as usual): 10
a minute and 60 a day, wrong codes included.

## Admin

"Promo codes" and "Promo code uses" under Billing; the owner's steps are in
`docs/deployment/app-platform.md` ("Creating a promo code"). Once a code has a use, a running hold or
an order that could still be paid, its code and percentage are read-only; with any order at all it
can't be deleted, only turned off. A plan that a code is limited to can't be deleted either, because
an empty plan list means every plan.
