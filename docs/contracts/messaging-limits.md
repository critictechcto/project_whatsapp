# Messaging limits contract

How UpChatz shows a workspace how much of Meta's messaging limit is left, and what campaigns do when Meta restricts sending. Backend: `apps.whatsapp.limits` (reading the tier), `apps.whatsapp.usage` (the estimate), `apps.campaigns.services` (auto-pause). Dashboard: `features/dashboard/whatsapp/limits/`. Conventions from `docs/contracts/wave-2.md` apply (errors, roles, `X-Workspace-ID`). Adding optional response fields is allowed; renaming or removing one needs a lead request.

## Meta's rules (checked 31 December 2026)

From Meta's [messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits) page:

- The limit is the number of **unique WhatsApp users** a business can deliver messages to **outside a customer service window**, in a **moving 24 hours**. It is not a daily reset at midnight: room for a customer comes back 24 hours after they were messaged.
- It is set **per business portfolio** and shared by every number of the portfolio. Tiers: 250 (start), 2,000, 10,000, 100,000, unlimited.
- Replies inside an open customer service window don't count. Meta's page counts only messages "outside of a customer service window".
- Meta has **no API for how much of the limit is used**, so UpChatz estimates it.
- The limit is read from the phone number field `whatsapp_business_manager_messaging_limit` (`TIER_250`, `TIER_2K`, `TIER_10K`, `TIER_100K`, `TIER_UNLIMITED`, or `TIER_NOT_SET`). The messaging limits page says "the `messaging_limit_tier`, which used to return the phone number's messaging limit, has been deprecated". It is still requested as a fallback. Both fields are asked for, and if Meta refuses one of them, the request is retried once without it.
- Meta's [upcoming messaging limits changes](https://developers.facebook.com/documentation/business-messaging/whatsapp/upcoming-messaging-limits-changes/) page says: "Starting October 7, 2025, we will instead calculate and set messaging limits on a business portfolio basis".
- Changes arrive in the `business_capability_update` webhook as `max_daily_conversations_per_business`. Meta's pages disagree on its values. The webhook reference lists `TIER_250` to `TIER_UNLIMITED`, its example sends the integer `2000`, and the changes page lists 2000, 10000, 100000 or UNLIMITED. So tier strings, integers and `UNLIMITED` (any case) are all accepted. The older `max_daily_conversation_per_phone` (webhooks v23 and older, removed February 2026) took integers, with `-1` meaning unlimited; it is read only when the newer field is missing.
- `phone_number_quality_update` may carry the same field. Its `current_limit` was removed in February 2026. On `THROUGHPUT_UPGRADE` it held the **throughput level**, not the limit, so it is never read as the limit.
- A capability update older than the tier already stored (by its `entry.time`) is skipped. Every capability update also queues a re-sync of the portfolio's numbers.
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

## Campaigns pause when Meta restricts or stops sending (`apps.campaigns.services`)

UpChatz doesn't hold sending back to stay under the limit, and it doesn't pause a campaign for nearing the limit. It pauses a running campaign when Meta reports a **number- or account-level problem**: a restriction, a registration problem, a test number without an approved display name, or maintenance. After such an error, every later message from that number or account would fail too.

| Code | Meta's meaning | Scope | Before this change | Now |
|---|---|---|---|---|
| 131048 | Restrictions on how many messages can be sent **from this phone number** | number | recipient failed, campaign went on | **pauses** running campaigns on the same number |
| 131064 | Account reached its messaging limit due to **template classification violations** | account | recipient failed (unmapped code), campaign went on | **pauses** running campaigns on the same account |
| 131031 | Account **restricted or disabled** for a policy violation (also failed data verification) | account | recipient failed, campaign went on | **pauses** (same account) |
| 368 | Account **restricted or disabled** for a policy violation | account | recipient failed, campaign went on | **pauses** (same account) |
| 131042 | **Payment method** error | account | recipient failed, campaign went on | **pauses** (same account) |
| 133010 | Phone number **not registered** on the WhatsApp Business Platform | number | recipient failed, campaign went on | **pauses** (same number) |
| 131045 | Message failed to send due to a phone number **registration error** | number | recipient failed (unmapped code; retried first on HTTP 5xx), campaign went on | **pauses** (same number) |
| 131037 | The **555 business phone number** has no approved display name (Meta's test numbers) | number | recipient failed (unmapped code), campaign went on | **pauses** (same number) |
| 131057 | Business Account is in **maintenance mode** (for example a throughput upgrade) | account | recipient failed (unmapped code), campaign went on | **pauses** (same account). Still unmapped: final at once on HTTP 4xx, retried first only on HTTP 5xx |
| 130497 | Account can't message users **in certain countries** | recipient | recipient failed (mapped as an account restriction) | recipient failed; now mapped as a recipient error; never pauses |
| 131026, 130472, 131049, 131050, 131047 | Per person | recipient | recipient failed | unchanged; never pauses |

Both paths go through `apply_delivery_update`, from `MessageDeliveryUpdated` with `status = failed`:

- the immediate API error when `inbox.dispatch_message` calls Meta;
- the later failed-status webhook.

Behaviour:

- **What pauses.** Every `running` campaign of the workspace on the same number (131048, 133010, 131045, 131037) or the same WhatsApp Business Account (the account codes) that still has `pending` recipients. Scheduled campaigns aren't paused. They stop at their own first failure once they start. This keeps a campaign due tomorrow from being blocked by a restriction that may lift by then.
- **What happens to recipients.** Untried recipients stay `pending`. Messages already queued but not yet handed to Meta are held until the campaign is resumed (wave-2.md, "Pause and cancel stop queued messages too"); only those being sent at that moment may still go out or fail. Recipients that failed stay `failed` and are never sent again by themselves.
- **Where it runs.** The pause runs in the Celery task `campaigns.pause_for_restriction`, queued on commit. It retries on database errors, so a failure isn't lost.
- **Duplicates.** Each campaign row is locked and paused only while `running`. Many failures make **one** pause, with one `last_error` and one `campaign.progress` frame.
- **Late or replayed failures.** A failure is dated by the message's send time: the recipient's `sent_at`, else the event time. If it is earlier than the campaign's `started_at` or its new `resumed_at`, it doesn't pause that campaign. Webhook retries of the same status change nothing.
- **Nothing left to send.** A campaign with no pending recipients isn't paused. Only the campaign whose message failed gets the reason as a note (`last_error`, `last_error_code`), if it has none, and it completes as usual. The same goes for a campaign that completed before Meta's failed status arrived. Such a campaign can't be resumed, so the note never asks to resume (`RestrictionPause.note_todo`; for 131057: "Wait a while before you send to these customers again.").
- **Retried errors.** An error the send task retries (any unmapped code Meta returns with HTTP 5xx, and the mapped transient ones) reaches campaigns only when the last retry fails (`inbox.tasks.MAX_SEND_RETRIES`, about 2.5 minutes). None of the pause codes is mapped as retryable on purpose: while a retry waits, `send_batch` keeps queuing batches, so a long delay would let the whole audience be queued and fail before the pause. A failed-status webhook is already final.
- **Registration.** UpChatz's own check (`sending.check_phone_number`) stops sends from a number it has as not registered before Meta is called. That path pauses with its own reason (`phone_number_not_registered` in `BLOCKING_ERROR_MESSAGES` and `send_batch`'s own check: `NOT_REGISTERED_PAUSED`, which says to use Retry registration when the number shows Failed, to wait when it shows Pending, and otherwise to contact UpChatz support, so the advice isn't lost when a message in flight meets the number already marked failed), and Meta's 133010/131045 come only while UpChatz still has the number as `registered`, so one problem never gets both. After either code the whatsapp app checks the number with Meta (`whatsapp.check_number_registration`: one read of the number, no registration call, so no registration attempt is used). It marks the number `failed` (`last_error_code` 133010 or 131045, `last_error` `UNREGISTERED_BY_META`) only if Meta's `platform_type` is one of Meta's documented values other than the Cloud API (`NOT_APPLICABLE`, `ON_PREMISE`; the Phone Numbers API reference lists `host_platform` as `CLOUD_API`, `ON_PREMISE`, `NOT_APPLICABLE` without saying which a deregistered number shows), and only while the number is still `registered`, isn't a coexistence number, its account is connected and has a token, the message was sent after the number's latest registration attempt, and Meta hasn't accepted a message from it since: no outbound message from this number in this workspace with a `wamid` and status `sent`, `delivered` or `read` was sent after the failed message (`accepted_since`, an existence check bounded by the `(workspace, created_at)` index with a one-hour look-back). A message Meta accepted and later reported failed doesn't count. Both this and the registration-attempt rule are checked before the read (a proof needs no read) and again under the lock. The stored `platform_type` plays no part: the daily refresh, the refresh button and Resync store Meta's value, so a number deregistered at Meta is often stored as `NOT_APPLICABLE` before its first 133010, and it is still marked. A missing, empty, unknown or `CLOUD_API` fresh value, any error from Meta (temporary ones are retried up to 3 times), bad task input (a naive or impossible time, a phone id that isn't a UUID) or an unavailable cache leaves the number as it is. The check doesn't change the default number and sends no realtime frame (none exists for numbers yet); the WhatsApp page shows the change at its next refresh.
  - **Few calls to Meta.** The task takes a cache key per number with `cache.add` (atomic) before the read, for 60 seconds (`CHECK_REGISTRATION_DEDUPE_SECONDS`). Errors at send and failed-status webhooks go through the same receiver, so a whole batch of failures makes one read.
  - **A seller registering at the same time.** The mark re-reads the number under `select_for_update` and updates it only where `registration_status='registered'`. Every call to Meta's register endpoint records an attempt before it is made, so a number registered again after the failed message has a newer attempt and is left alone. No separate "registered at" time is stored; the attempt is its lower bound.
  - **Only the check marks numbers.** `sync_phone_number` (the refresh button, the daily `whatsapp.refresh_all_phone_numbers` and onboarding) never changes `registration_status`. Resync and Retry registration re-run onboarding, which asks Meta to register numbers that can't send (one attempt each, the seller's action); only Meta's acceptance makes the number `registered`.
  - The WhatsApp page then offers "Retry registration" in the number's menu (each press is one registration attempt, `MAX_REGISTRATION_ATTEMPTS` in 72 hours), and `resume` is refused with `phone_number_not_registered` ("This WhatsApp number isn't registered for sending. An admin can register it again on the WhatsApp page, or contact UpChatz support.") until the number is registered again; then it sends only the `pending` recipients. A failed number also stops inbox replies, shop messages and automations from it, as for any number that isn't registered. The pause reason is true in both cases: "On the WhatsApp page, if the number shows Failed, open the menu next to it and choose Retry registration. If it still shows Registered, check it in WhatsApp Manager and contact UpChatz support; we'll help you get it sending again." What staff can do when Meta's data still shows the number on the Cloud API: after checking it in WhatsApp Manager, set its `registration_status` to `failed` in Django admin, so Retry registration appears; or the seller disconnects and connects the account again, which registers its numbers again (`reset_registration`).
- **Release note (owner, before deploying the number check).** Run this read-only query on production. If it returns rows, list them for the user before releasing: these registered numbers already have a non-Cloud platform stored, and the next 133010/131045 from one of them, with no message accepted since, marks it failed.

  ```sql
  SELECT id, workspace_id, display_phone_number, platform_type
  FROM whatsapp_phonenumber
  WHERE registration_status = 'registered'
    AND is_coexistence = false
    AND COALESCE(platform_type, '') <> 'CLOUD_API';
  ```

- **Resume.** `resume` is manual only. It sets `resumed_at`, clears `last_error` and `last_error_code`, and sends only `pending` recipients, so nobody is sent twice. The message idempotency key is `campaign:<id>:recipient:<id>`.

`Campaign` gains:

- `resumed_at`: nullable; not in the API;
- `last_error_code`: string, `""` by default, in the API. It holds Meta's code when Meta stopped messages: one of the pause codes above, or `131049` for the per-person marketing note.

The dashboard links `last_error_code` to its section of `/help/message-not-delivered/` with `failureHelpAnchor`. `last_error` says what happened, that the campaign paused, what to do and "Then resume the campaign". Migration `campaigns.0002` is additive: `last_error_code` has a database default and `resumed_at` is nullable.
