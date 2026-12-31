# Messaging limits contract

How UpChatz shows a workspace how much of Meta's messaging limit is left, and what campaigns do when Meta restricts sending. Backend: `apps.whatsapp.limits` (reading the tier), `apps.whatsapp.usage` (the estimate), `apps.campaigns.services` (auto-pause). Dashboard: `features/dashboard/whatsapp/limits/`. Conventions from `docs/contracts/wave-2.md` apply (errors, roles, `X-Workspace-ID`). Adding optional response fields is allowed; renaming or removing one needs a lead request.

## Meta's rules (checked 31 December 2026)

From Meta's [messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits) page:

- The limit is the number of **unique WhatsApp users** a business can deliver messages to **outside a customer service window**, in a **moving 24 hours**. It is not a daily reset at midnight: room for a customer comes back 24 hours after they were messaged.
- It is set **per business portfolio** and shared by every number of the portfolio. Tiers: 250 (start), 2,000, 10,000, 100,000, unlimited.
- Replies inside an open customer service window don't count. Meta's page counts only messages "outside of a customer service window".
- Meta has **no API for how much of the limit is used**, so UpChatz estimates it.
- The limit is read from the phone number field `whatsapp_business_manager_messaging_limit` (`TIER_250`, `TIER_2K`, `TIER_10K`, `TIER_100K`, `TIER_UNLIMITED`, or `TIER_NOT_SET`). `messaging_limit_tier` is deprecated. On Graph API v24.0 and later it returns the portfolio limit too (changelog 8 October 2025), so it stays as a fallback.
- Changes arrive in the `business_capability_update` webhook as `max_daily_conversations_per_business`. Meta documents tier strings, but its example sends an integer (`2000`), and `-1` means unlimited, so both are accepted. Webhooks v23 and older sent `max_daily_conversation_per_phone` until February 2026. `phone_number_quality_update` may carry the same field. Its `current_limit` was removed in February 2026, and on `THROUGHPUT_UPGRADE` it held the **throughput level**, not the limit, so it is never read as the limit.
- Meta documents **no error code** for going over the limit. The closest codes are 131048 (sending from the number restricted) and 131064 (account limited for template category violations).

## Reading the tier (`apps.whatsapp.limits`)

- Phone number calls request both fields. If Meta refuses the field list (error 100 "nonexisting field"), the call is retried once without the new field.
- Only values matching `^TIER_[A-Z0-9_]+$`, up to 32 characters, are stored. `TIER_NOT_SET`, blank or anything else is stored as `""`, which means unknown. Connecting and syncing never fail because of this value.
- `PhoneNumber.messaging_limit_tier` holds the portfolio limit and `PhoneNumber.messaging_limit_updated_at` records when it was read. A `business_capability_update` (or a quality update with `max_daily_conversations_per_business`) writes the tier to every number of the workspace in the same portfolio. Numbers in other workspaces are never written. An account without a portfolio id updates only its own numbers.

## `GET /api/v1/whatsapp/messaging-limits/` → `MessagingLimits`

Any member (viewer and up), every plan. Cached for 60 seconds per workspace.

| `MessagingLimits` | Type |
|---|---|
| `generated_at` | datetime |
| `portfolios` | `MessagingLimitPortfolio[]`. Empty means no number is connected. |

| `MessagingLimitPortfolio` | Type |
|---|---|
| `key` | string: the business portfolio id, or `waba:<account uuid>` when Meta gave none |
| `business_id` | string or null (null: portfolio unknown) |
| `limit_tier` | string or null, e.g. `TIER_250` |
| `limit` | integer or null (null when unlimited or unknown) |
| `limit_state` | `MessagingLimitStateEnum`: `known`, `unlimited`, `unknown` |
| `used` | integer, estimate |
| `remaining` | integer or null, estimate: `max(limit − used, 0)`; null when unlimited or unknown |
| `level` | `MessagingLimitLevelEnum`: `ok`, `nearly_used` (used ≥ 80% of the limit), `used_up` (used ≥ limit), `unlimited`, `unknown` |
| `limit_synced_at` | datetime or null: when the limit was last read from Meta |
| `next_frees_up_at` | datetime or null: when the first counted customer's 24 hours end |
| `frees_up` | `MessagingLimitFreesUp[]`: `until` (datetime, the end of an hour from now) and `count` (customers whose 24 hours end within that hour). Hours with none are left out, at most 24 entries. |
| `numbers` | `MessagingLimitNumber[]`: `id`, `display_phone_number`, `verified_name`. These are the workspace's connected numbers in this portfolio. |

Grouping: numbers are grouped by `WhatsAppBusinessAccount.business_id`, or `waba:<pk>` when it is blank. A portfolio is listed when at least one of its numbers is connected: the account isn't `disconnected` and the number isn't `deregistered`. Messages from its other numbers still count. The tier shown is the one most recently read from Meta among those numbers.

### How `used` is estimated

A customer (contact) counts **once per portfolio** when, in the last 24 hours, one of the portfolio's numbers **in this workspace** sent them a message that meets all of these:

- it is a template message (`type = template`);
- Meta accepted it (it has a `wamid`);
- it isn't `failed`;
- its `sent_at` is in the last 24 hours;
- **no message from the customer** arrived in that conversation in the 24 hours before the send.

The last rule stands in for "sent outside a customer service window", because the window's state at send time isn't stored. `next_frees_up_at` and `frees_up` use each counted customer's **latest** counted send plus 24 hours.

Accuracy. It is an estimate, and the dashboard says so:

- **Too low:** messages sent from another tool, another app or another workspace on the same portfolio aren't counted.
- **Too high:** a template Meta accepted but never delivered counts until Meta reports it failed. A window opened by an ad (free entry point) or by a customer reply that UpChatz missed isn't seen, so that send counts.
- **Windows:** the window is treated as starting when UpChatz stored the customer's message, which is within seconds of Meta's time.
- **Tenancy:** another UpChatz workspace sharing the portfolio is never counted, and its existence is never shown.

Queries: one query for the workspace's numbers, then one aggregate query per portfolio. That query groups by contact inside and by hour outside. It uses the partial index `inbox_msg_tmpl_sent_idx` on `inbox_message (workspace_id, sent_at) WHERE direction = 'outbound' AND type = 'template' AND wamid IS NOT NULL`, which is built `CONCURRENTLY` (migration `inbox.0007`). The `NOT EXISTS` check for inbound messages uses `(conversation_id, created_at)`.

### Dashboard states

| State | When | Shown |
|---|---|---|
| No number | `portfolios` empty | "Connect a number to see your limit." |
| Known | `level` `ok` | "About N of L customers left (last 24 hours)", with a bar |
| Nearly used | `level` `nearly_used` | Same, amber, with when room comes back |
| Used up | `level` `used_up` | "About 0 of L left": new customers outside a chat may not get messages until room comes back |
| Unlimited | `level` `unlimited` | "No daily limit from Meta", and the count sent |
| Unknown limit | `level` `unknown` | "Meta hasn't told us your limit yet", and the count sent |
| Portfolio unknown | `business_id` null | The same, with "Meta didn't share which business portfolio this account belongs to, so it is counted on its own" |

The display always says: it is an estimate; messages sent from other tools aren't counted; replies inside the 24-hour window don't use the limit; room comes back 24 hours after each customer was messaged, not at midnight; the limit is set by Meta. It is kept separate from error 131049, Meta's per-person marketing limit, for which Meta publishes no number.

The campaign review step compares the eligible audience with `remaining` for the campaign number's portfolio. When the audience is bigger, it shows a warning with two choices: a smaller audience, or scheduling for later. Launching is never blocked.
